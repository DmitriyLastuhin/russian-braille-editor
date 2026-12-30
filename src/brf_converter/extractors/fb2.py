from __future__ import annotations

from pathlib import Path

from lxml import etree

from ..emphasis import mark_text
from ..models import Block, Extraction
from .common import add_block, table_to_blocks


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _inline(el, active_style: str = "") -> str:
    parts = [el.text or ""]
    for child in el:
        name = _local(child.tag)
        style = active_style
        if not style and name in {"emphasis", "strong"}:
            style = "italic" if name == "emphasis" else "bold"
        inner = _inline(child, style)
        if style and not active_style:
            inner = mark_text(inner, style)
        parts.append(inner)
        if child.tail:
            parts.append(child.tail)
    return "".join(parts)


def _text(el) -> str:
    return " ".join(_inline(el).split())


def extract_fb2(path: Path) -> Extraction:
    parser = etree.XMLParser(recover=True, resolve_entities=False, no_network=True)
    tree = etree.parse(str(path), parser)
    root = tree.getroot()
    blocks: list[Block] = []
    warnings: list[str] = []

    def handle_poem(el, kind: str = "verse") -> None:
        for child in el:
            name = _local(child.tag)
            if name in {"stanza", "epigraph"}:
                handle_poem(child, kind)
            elif name == "v":
                text = _text(child)
                if text:
                    add_block(blocks, kind, text)
            elif name == "text-author":
                text = _text(child)
                if text:
                    add_block(blocks, "paragraph", "Автор: " + text)
            elif name in {"title", "subtitle"}:
                text = _text(child)
                if text:
                    add_block(blocks, "heading", text, 2)
            elif name == "p":
                text = _text(child)
                if text:
                    add_block(blocks, "paragraph", text)

    def handle_table(el) -> None:
        rows: list[list[str]] = []
        for tr in el:
            if _local(tr.tag) != "tr":
                continue
            cells: list[str] = []
            for cell in tr:
                if _local(cell.tag) in {"td", "th"}:
                    cells.append(_text(cell))
            if cells:
                rows.append(cells)
        if rows:
            blocks.extend(table_to_blocks(rows, has_header=False, caption="Таблица"))

    def handle_section(el, depth: int) -> None:
        for child in el:
            name = _local(child.tag)
            if name == "title":
                parts = [_text(p) for p in child if _local(p.tag) in {"p", "subtitle"}]
                text = " ".join(p for p in parts if p) or _text(child)
                if text:
                    add_block(blocks, "heading", text, max(1, depth))
            elif name == "section":
                handle_section(child, depth + 1)
            elif name == "p":
                text = _text(child)
                if text:
                    add_block(blocks, "paragraph", text)
            elif name == "subtitle":
                text = _text(child)
                if text:
                    add_block(blocks, "heading", text, max(2, depth + 1))
            elif name in {"epigraph", "cite", "annotation"}:
                # Extract block children as quotes.
                before = len(blocks)
                for sub in child:
                    subname = _local(sub.tag)
                    if subname == "p":
                        text = _text(sub)
                        if text:
                            add_block(blocks, "quote", text)
                    elif subname == "poem":
                        handle_poem(sub, "verse")
                    elif subname == "subtitle":
                        add_block(blocks, "quote", _text(sub))
                    elif subname in {"empty-line"}:
                        continue
                    else:
                        text = _text(sub)
                        if text:
                            add_block(blocks, "quote", text)
                if len(blocks) == before:
                    text = _text(child)
                    if text:
                        add_block(blocks, "quote", text)
            elif name == "poem":
                handle_poem(child)
            elif name == "stanza":
                handle_poem(child)
            elif name == "empty-line":
                continue
            elif name == "table":
                handle_table(child)
            elif name in {"image", "binary"}:
                continue
            else:
                text = _text(child)
                if text:
                    add_block(blocks, "paragraph", text)

    bodies = [el for el in root if _local(el.tag) == "body"]
    for body in bodies:
        bname = (body.get("name") or "").lower()
        if bname in {"notes", "comments"}:
            has_title = any(_local(child.tag) == "title" for child in body)
            if not has_title:
                add_block(blocks, "heading", "Примечания" if bname == "notes" else "Комментарии", 1)
            handle_section(body, 1)
        else:
            first = True
            for child in body:
                name = _local(child.tag)
                if name == "title" and first:
                    parts = [_text(p) for p in child if _local(p.tag) in {"p", "subtitle"}]
                    text = " ".join(p for p in parts if p) or _text(child)
                    if text:
                        add_block(blocks, "heading", text, 1)
                    first = False
                elif name == "section":
                    handle_section(child, 1)
                    first = False
                elif name == "epigraph":
                    for sub in child:
                        if _local(sub.tag) == "p":
                            add_block(blocks, "quote", _text(sub))
                    first = False
                elif name == "p":
                    add_block(blocks, "paragraph", _text(child))
                    first = False
                elif name == "image":
                    continue

    if not blocks:
        warnings.append("FB2 не содержит читаемого текста")
    return Extraction(blocks=blocks, warnings=warnings)
