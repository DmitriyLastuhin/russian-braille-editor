from __future__ import annotations

import re
import zipfile
from pathlib import Path

from docx import Document
from docx.oxml.ns import qn
from docx.table import Table
from docx.text.paragraph import Paragraph
from lxml import etree

from ..models import Block, Extraction
from .common import add_block, normalize_bullet, table_to_blocks


_W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_HEADING_RE = re.compile(r"(?:heading|заголовок)\s*([1-9])", re.IGNORECASE)


def _style_name(paragraph: Paragraph) -> str:
    try:
        return paragraph.style.name or ""
    except Exception:
        return ""


def _heading_level(paragraph: Paragraph) -> int | None:
    p_pr = paragraph._p.pPr
    if p_pr is not None:
        outline = p_pr.find(qn("w:outlineLvl"))
        if outline is not None:
            try:
                value = int(outline.get(qn("w:val")))
                if 0 <= value <= 8:
                    return value + 1
            except (TypeError, ValueError):
                pass
    name = _style_name(paragraph)
    m = _HEADING_RE.search(name)
    if m:
        return int(m.group(1))
    low = name.casefold()
    if low in {"title", "название"}:
        return 1
    if low in {"subtitle", "подзаголовок"}:
        return 2
    return None


def _has_numbering(paragraph: Paragraph) -> bool:
    p_pr = paragraph._p.pPr
    return bool(p_pr is not None and p_pr.numPr is not None)


def _numbering_id(paragraph: Paragraph) -> tuple[str, int]:
    p_pr = paragraph._p.pPr
    if p_pr is None or p_pr.numPr is None:
        return "", 0
    num_id = p_pr.numPr.numId.val if p_pr.numPr.numId is not None else 0
    ilvl = p_pr.numPr.ilvl.val if p_pr.numPr.ilvl is not None else 0
    return str(num_id), int(ilvl)


def _row_is_header(row) -> bool:
    tr_pr = row._tr.trPr
    if tr_pr is not None and tr_pr.find(qn("w:tblHeader")) is not None:
        return True
    # Fallback: a fully bold first row is conventionally a header row.
    cells = row.cells
    if not cells:
        return False
    saw_text = False
    for cell in cells:
        text = cell.text.strip()
        if not text:
            continue
        saw_text = True
        for paragraph in cell.paragraphs:
            for run in paragraph.runs:
                if run.text.strip() and not run.bold:
                    return False
    return saw_text


def _read_notes(zf: zipfile.ZipFile, name: str) -> list[str]:
    if name not in zf.namelist():
        return []
    try:
        root = etree.fromstring(zf.read(name))
    except Exception:
        return []
    result: list[str] = []
    for note in root.findall(f"{{{_W_NS}}}footnote"):
        typ = note.get(f"{{{_W_NS}}}type", "")
        if typ in {"separator", "continuationSeparator", "continuationNotice"}:
            continue
        parts = [t.text or "" for t in note.iter(f"{{{_W_NS}}}t")]
        text = " ".join("".join(parts).split())
        if text:
            result.append(text)
    return result


def extract_docx(path: Path) -> Extraction:
    doc = Document(str(path))
    blocks: list[Block] = []
    warnings: list[str] = []
    counters: dict[tuple[str, int], int] = {}

    body = doc.element.body
    for child in body.iterchildren():
        if child.tag == qn("w:p"):
            paragraph = Paragraph(child, doc)
            text = paragraph.text
            if not text.strip():
                continue
            level = _heading_level(paragraph)
            style = _style_name(paragraph).casefold()
            if level is not None:
                for line in [x.strip() for x in text.splitlines() if x.strip()]:
                    add_block(blocks, "heading", line, level)
                continue

            style_id = (paragraph.style.style_id or "").casefold() if paragraph.style else ""
            compact_style = (style + " " + style_id).replace(" ", "")
            style_is_bullet = "listbullet" in compact_style or "маркированн" in compact_style
            style_is_number = (
                "listnumber" in compact_style
                or "listnumbered" in compact_style
                or "numberlist" in compact_style
                or "нумерованн" in compact_style
            )
            is_list = _has_numbering(paragraph) or style_is_bullet or style_is_number
            if is_list:
                num_id, ilvl = _numbering_id(paragraph)
                key = (num_id, ilvl) if num_id else ("style", 0)
                is_numbered = style_is_number or (
                    _has_numbering(paragraph)
                    and any(word in style for word in ("number", "нумер", "numbered"))
                )
                if is_numbered:
                    counters[key] = counters.get(key, 0) + 1
                    prefix = f"{counters[key]}. "
                else:
                    prefix = "• "
                text = normalize_bullet(text)
                if not (text.startswith("• ") or re.match(r"^\d+[.)]\s", text)):
                    text = prefix + text.lstrip()
                for line in [x.strip() for x in text.splitlines() if x.strip()]:
                    add_block(blocks, "list_item", line)
            else:
                lines = [x.strip() for x in text.splitlines() if x.strip()]
                kind = "verse" if len(lines) > 1 else "paragraph"
                for line in lines:
                    add_block(blocks, kind, line)
        elif child.tag == qn("w:tbl"):
            table = Table(child, doc)
            rows = [[cell.text for cell in row.cells] for row in table.rows]
            if not rows:
                continue
            has_header = _row_is_header(table.rows[0])
            blocks.extend(table_to_blocks(rows, has_header=has_header))

    footnotes: list[str] = []
    endnotes: list[str] = []
    try:
        with zipfile.ZipFile(path) as zf:
            footnotes = _read_notes(zf, "word/footnotes.xml")
            endnotes = _read_notes(zf, "word/endnotes.xml")
    except (OSError, zipfile.BadZipFile):
        warnings.append("не удалось проверить сноски DOCX")

    if footnotes or endnotes:
        add_block(blocks, "heading", "Примечания", 1)
        number = 1
        for note in footnotes + endnotes:
            add_block(blocks, "footnote", f"{number}. {normalize_bullet(note)}")
            number += 1

    if not blocks:
        warnings.append("DOCX не содержит текста")
    return Extraction(blocks=blocks, warnings=warnings)
