from __future__ import annotations

import zipfile
from pathlib import Path

from lxml import etree

from ..emphasis import mark_text
from ..models import Block, Extraction
from .common import add_block, table_to_blocks


_NS = {
    "office": "urn:oasis:names:tc:opendocument:xmlns:office:1.0",
    "style": "urn:oasis:names:tc:opendocument:xmlns:style:1.0",
    "text": "urn:oasis:names:tc:opendocument:xmlns:text:1.0",
    "table": "urn:oasis:names:tc:opendocument:xmlns:table:1.0",
    "fo": "urn:oasis:names:tc:opendocument:xmlns:xsl-fo-compatible:1.0",
}
_TEXT_NS = "{" + _NS["text"] + "}"
_TABLE_NS = "{" + _NS["table"] + "}"
_STYLE_NS = "{" + _NS["style"] + "}"
_FO_NS = "{" + _NS["fo"] + "}"


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def extract_odt(
    path: Path,
    *,
    inline_footnotes: bool = False,
    include_note_references: bool = True,
) -> Extraction:
    with zipfile.ZipFile(path) as zf:
        if "META-INF/manifest.xml" in zf.namelist():
            manifest = zf.read("META-INF/manifest.xml").decode("utf-8", "ignore")
            if "encryption-data" in manifest:
                raise ValueError("ODT защищён паролем или зашифрован")
        content = zf.read("content.xml")
        styles_content = zf.read("styles.xml") if "styles.xml" in zf.namelist() else None
    parser = etree.XMLParser(resolve_entities=False, no_network=True, recover=True)
    root = etree.fromstring(content, parser)
    style_roots = [root]
    if styles_content:
        style_roots.append(etree.fromstring(styles_content, parser))

    style_props: dict[str, tuple[str | None, bool | None, bool | None]] = {}
    for style_root in style_roots:
        for style in style_root.iter():
            if _local(style.tag) != "style":
                continue
            name = style.get(_STYLE_NS + "name")
            if not name:
                continue
            prop = style.find(_STYLE_NS + "text-properties")
            bold: bool | None = None
            italic: bool | None = None
            if prop is not None:
                weight = prop.get(_FO_NS + "font-weight")
                if weight is not None:
                    weight = weight.strip().lower()
                    bold = weight in {"bold", "bolder"} or (
                        weight.isdigit() and int(weight) >= 600
                    )
                slant = prop.get(_FO_NS + "font-style")
                if slant is not None:
                    italic = slant.strip().lower() in {"italic", "oblique"}
            style_props[name] = (
                style.get(_STYLE_NS + "parent-style-name"),
                bold,
                italic,
            )

    def style_emphasis(name: str | None) -> str:
        if not name:
            return ""
        seen: set[str] = set()
        bold_known: bool | None = None
        italic_known: bool | None = None
        while name and name not in seen:
            seen.add(name)
            parent, bold, italic = style_props.get(name, (None, None, None))
            if bold_known is None and bold is not None:
                bold_known = bold
            if italic_known is None and italic is not None:
                italic_known = italic
            name = parent
        if bold_known:
            return "bold"
        if italic_known:
            return "italic"
        return ""

    blocks: list[Block] = []
    warnings: list[str] = []
    notes: list[str] = []

    def collect(el, active_style: str = "") -> str:
        parts: list[str] = []
        if el.text:
            parts.append(el.text)
        for child in el:
            name = _local(child.tag)
            if name == "note":
                note_body = None
                for sub in child.iter():
                    if _local(sub.tag) == "note-body":
                        note_body = sub
                        break
                if note_body is not None:
                    note_text = " ".join(collect(note_body).split())
                    if inline_footnotes:
                        parts.append(f" (сноска: {note_text})")
                    else:
                        notes.append(note_text)
                        if include_note_references:
                            parts.append(f"[{len(notes)}]")
            elif name == "line-break":
                parts.append("\n")
            elif name == "tab":
                parts.append(" ")
            elif name == "s":
                try:
                    count = int(child.get(_TEXT_NS + "c", "1"))
                except ValueError:
                    count = 1
                parts.append(" " * min(count, 20))
            elif name in {"annotation", "tracked-changes"}:
                pass
            else:
                inner = collect(child, active_style)
                style = style_emphasis(child.get(_TEXT_NS + "style-name"))
                if style and not active_style and inner.strip():
                    inner = mark_text(inner, style)
                parts.append(inner)
            if child.tail:
                parts.append(child.tail)
        return "".join(parts)

    def add_paragraph(el, kind: str, level: int = 0) -> None:
        text = collect(el)
        for line in [ln.strip() for ln in text.splitlines() if ln.strip()]:
            add_block(blocks, kind, " ".join(line.split()), level)

    def handle_list(el, level: int = 0) -> None:
        for item in el:
            if _local(item.tag) != "list-item":
                continue
            first = True
            for child in item:
                name = _local(child.tag)
                if name == "p":
                    text = " ".join(collect(child).split())
                    if text:
                        add_block(
                            blocks,
                            "list_item",
                            ("• " if first else "") + text,
                        )
                    first = False
                elif name == "h":
                    add_paragraph(child, "heading", _heading_level(child))
                elif name == "list":
                    handle_list(child, level + 1)

    def handle_table(el) -> None:
        header_rows: list[list[str]] = []
        body_rows: list[list[str]] = []

        def row_cells(row) -> list[str]:
            result: list[str] = []
            for cell in row:
                if _local(cell.tag) not in {"table-cell", "covered-table-cell"}:
                    continue
                text = " ".join(collect(cell).split())
                try:
                    repeated = int(cell.get(_TABLE_NS + "number-columns-repeated", "1"))
                except ValueError:
                    repeated = 1
                result.append(text)
                if repeated > 1 and len(result) < 64:
                    result.extend([""] * (min(repeated, 64 - len(result)) - 1))
            return result

        for child in el:
            name = _local(child.tag)
            if name == "table-header-rows":
                for row in child:
                    if _local(row.tag) == "table-row":
                        header_rows.append(row_cells(row))
            elif name == "table-row":
                body_rows.append(row_cells(child))
            elif name == "table-row-group":
                for row in child:
                    if _local(row.tag) == "table-row":
                        body_rows.append(row_cells(row))
        rows = header_rows + body_rows
        if header_rows:
            blocks.extend(table_to_blocks(rows, has_header=True))
        elif rows:
            blocks.extend(table_to_blocks(rows, has_header=False))

    def handle_text_node(el) -> None:
        for child in el:
            name = _local(child.tag)
            if name == "p":
                add_paragraph(child, "paragraph")
            elif name == "h":
                add_paragraph(child, "heading", _heading_level(child))
            elif name == "list":
                handle_list(child)
            elif name == "table":
                handle_table(child)
            elif name in {"section", "index-body"}:
                handle_text_node(child)
            elif name in {"table-of-content", "alphabetical-index", "illustration-index", "object-index", "user-index", "bibliography"}:
                # Generated tables of contents duplicate headings.  Omit them.
                continue
            elif name in {"soft-page-break", "sequence-decls", "variable-decls"}:
                continue
            elif name == "section-source":
                continue
            else:
                # Other text-ish blocks, e.g. tracked changes or wrapper.
                if name in {"tracked-changes", "change-info", "deletion", "insertion"}:
                    continue
                if child.find(".//" + _TEXT_NS + "p") is not None:
                    handle_text_node(child)

    body_text = root.find(".//office:body/office:text", _NS)
    if body_text is None:
        raise ValueError("в ODT не найден office:text")
    handle_text_node(body_text)

    if notes and not inline_footnotes:
        add_block(blocks, "heading", "Примечания", 1)
        for number, note in enumerate(notes, 1):
            if note:
                add_block(blocks, "footnote", f"{number}. {note}")

    if not blocks:
        warnings.append("ODT не содержит читаемого текста")
    return Extraction(blocks=blocks, warnings=warnings)


def _heading_level(el) -> int:
    try:
        return max(1, int(el.get(_TEXT_NS + "outline-level", "1")))
    except (TypeError, ValueError):
        return 1
