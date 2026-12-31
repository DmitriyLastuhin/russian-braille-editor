from __future__ import annotations

import re
import zipfile
from pathlib import Path

from docx import Document
from docx.oxml.ns import qn
from docx.table import Table
from docx.text.paragraph import Paragraph
from docx.text.run import Run
from lxml import etree

from ..models import Block, Extraction
from .common import add_block, normalize_bullet, table_to_blocks


_W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_MC_FALLBACK = (
    "{http://schemas.openxmlformats.org/markup-compatibility/2006}Fallback"
)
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


def _read_notes(zf: zipfile.ZipFile, name: str) -> dict[str, str]:
    if name not in zf.namelist():
        return {}
    try:
        root = etree.fromstring(zf.read(name))
    except Exception:
        return {}
    result: dict[str, str] = {}
    for note in root.findall(f"{{{_W_NS}}}footnote"):
        typ = note.get(f"{{{_W_NS}}}type", "")
        if typ in {"separator", "continuationSeparator", "continuationNotice"}:
            continue
        note_id = note.get(f"{{{_W_NS}}}id")
        parts = [t.text or "" for t in note.iter(f"{{{_W_NS}}}t")]
        text = " ".join("".join(parts).split())
        if text and note_id is not None:
            result[str(note_id)] = text
    return result


def _effective_flag(run: Run, paragraph: Paragraph, attr: str) -> bool:
    value = getattr(run, attr)
    if value is not None:
        return bool(value)
    style = run.style
    seen: set[int] = set()
    while style is not None and id(style) not in seen:
        seen.add(id(style))
        value = getattr(style.font, attr)
        if value is not None:
            return bool(value)
        style = style.base_style
    style = paragraph.style
    seen.clear()
    while style is not None and id(style) not in seen:
        seen.add(id(style))
        value = getattr(style.font, attr)
        if value is not None:
            return bool(value)
        style = style.base_style
    return False


def _paragraph_text(
    paragraph: Paragraph,
    *,
    inline_footnotes: bool,
    footnotes: dict[str, str],
    endnotes: dict[str, str],
) -> tuple[str, list[tuple[int, int, str]]]:
    """Return paragraph text plus character spans carrying italic/bold."""

    parts: list[str] = []
    spans: list[tuple[int, int, str]] = []
    offset = 0
    top = paragraph._p
    for r_el in top.iter(qn("w:r")):
        # Do not absorb runs that belong to text boxes or other nested
        # paragraphs anchored to this one.  The same text box can occur twice
        # as a DrawingML/VML alternative, and merging it here duplicates text.
        ancestor = r_el.getparent()
        inside_nested_paragraph = False
        while ancestor is not None and ancestor is not top:
            if ancestor.tag == qn("w:p"):
                inside_nested_paragraph = True
                break
            ancestor = ancestor.getparent()
        if inside_nested_paragraph or ancestor is not top:
            continue
        run = Run(r_el, paragraph)
        text = run.text
        style = ""
        if text.strip():
            if _effective_flag(run, paragraph, "bold"):
                style = "bold"
            elif _effective_flag(run, paragraph, "italic"):
                style = "italic"
        if style:
            start, end = offset, offset + len(text)
            while start < end and text[start - offset].isspace():
                start += 1
            while end > start and text[end - offset - 1].isspace():
                end -= 1
            if end > start:
                spans.append((start, end, style))
        parts.append(text)
        offset += len(text)
        if inline_footnotes:
            notes: list[str] = []
            for ref in r_el.iter():
                if ref.tag == qn("w:footnoteReference"):
                    note_id = ref.get(qn("w:id"))
                    note_text = footnotes.get(str(note_id)) if note_id is not None else None
                    if note_text:
                        notes.append(note_text)
                elif ref.tag == qn("w:endnoteReference"):
                    note_id = ref.get(qn("w:id"))
                    note_text = endnotes.get(str(note_id)) if note_id is not None else None
                    if note_text:
                        notes.append(note_text)
            if notes:
                addition = "".join(f" (сноска: {note})" for note in notes)
                parts.append(addition)
                offset += len(addition)
    return "".join(parts), spans


def _textbox_paragraphs(container, document) -> list[Paragraph]:
    """Return paragraphs from unique Word text boxes below *container*.

    Modern Word files store each floating text box twice: a DrawingML copy
    inside mc:Choice and a VML fallback inside mc:Fallback.  Only the Choice
    copy is used.  Paragraphs inside nested text boxes are handled when their
    own text box is visited, so they are not returned twice.
    """

    result: list[Paragraph] = []
    for content in container.iter(qn("w:txbxContent")):
        if any(ancestor.tag == _MC_FALLBACK for ancestor in content.iterancestors()):
            continue
        for p_el in content.iter(qn("w:p")):
            nearest_box = next(
                (
                    ancestor
                    for ancestor in p_el.iterancestors()
                    if ancestor.tag == qn("w:txbxContent")
                ),
                None,
            )
            if nearest_box is content:
                result.append(Paragraph(p_el, document))
    return result


def extract_docx(path: Path, *, inline_footnotes: bool = False) -> Extraction:
    doc = Document(str(path))
    blocks: list[Block] = []
    warnings: list[str] = []
    counters: dict[tuple[str, int], int] = {}
    footnotes: dict[str, str] = {}
    endnotes: dict[str, str] = {}
    try:
        with zipfile.ZipFile(path) as zf:
            footnotes = _read_notes(zf, "word/footnotes.xml")
            endnotes = _read_notes(zf, "word/endnotes.xml")
    except (OSError, zipfile.BadZipFile):
        warnings.append("не удалось проверить сноски DOCX")

    def add_paragraph(paragraph: Paragraph) -> None:
        text, emphasis = _paragraph_text(
            paragraph,
            inline_footnotes=inline_footnotes,
            footnotes=footnotes,
            endnotes=endnotes,
        )
        if not text.strip():
            return
        level = _heading_level(paragraph)
        style = _style_name(paragraph).casefold()
        if level is not None:
            for line in [x.strip() for x in text.splitlines() if x.strip()]:
                add_block(blocks, "heading", line, level)
            return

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
            if len(lines) == 1 and emphasis:
                offset = len(text) - len(text.lstrip())
                stripped = text.strip()
                adjusted = [
                    (max(0, start - offset), min(len(stripped), end - offset), style)
                    for start, end, style in emphasis
                ]
                blocks[-1].emphasis = [
                    (start, end, style)
                    for start, end, style in adjusted
                    if end > start
                ]

    def add_textbox_paragraphs(container) -> None:
        for extra in _textbox_paragraphs(container, doc):
            add_paragraph(extra)

    body = doc.element.body
    for child in body.iterchildren():
        if child.tag == qn("w:p"):
            paragraph = Paragraph(child, doc)
            add_paragraph(paragraph)
            add_textbox_paragraphs(child)
        elif child.tag == qn("w:tbl"):
            table = Table(child, doc)
            rows = [[cell.text for cell in row.cells] for row in table.rows]
            if not rows:
                continue
            has_header = _row_is_header(table.rows[0])
            blocks.extend(table_to_blocks(rows, has_header=has_header))
            add_textbox_paragraphs(child)

    if not inline_footnotes and (footnotes or endnotes):
        add_block(blocks, "heading", "Примечания", 1)
        number = 1
        for note in list(footnotes.values()) + list(endnotes.values()):
            add_block(blocks, "footnote", f"{number}. {normalize_bullet(note)}")
            number += 1

    if not blocks:
        warnings.append("DOCX не содержит текста")
    return Extraction(blocks=blocks, warnings=warnings)
