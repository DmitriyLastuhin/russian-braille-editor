from __future__ import annotations

import warnings
from pathlib import Path

from bs4 import BeautifulSoup, NavigableString, Tag

from ..emphasis import mark_text
from ..models import Block, Extraction
from .common import add_block, normalize_bullet, table_to_blocks


_HEADINGS = {f"h{i}": i for i in range(1, 7)}
_SKIP = {"script", "style", "noscript", "template", "svg", "canvas", "math"}
_CONTAINERS = {
    "html", "body", "main", "article", "section", "div", "header", "footer",
    "aside", "figure", "figcaption", "details", "summary", "center", "font",
    "blockquote", "dl", "dt", "dd", "fieldset", "form", "hgroup", "address",
}


def _own_text(el: Tag, active_style: str = "") -> str:
    parts: list[str] = []
    for child in el.children:
        if isinstance(child, NavigableString):
            parts.append(str(child))
        elif isinstance(child, Tag):
            name = child.name.lower()
            if name == "br":
                parts.append("\n")
            elif name in _SKIP:
                continue
            elif active_style:
                parts.append(_own_text(child, active_style))
            else:
                style = (
                    "bold" if name in {"b", "strong"}
                    else "italic" if name in {"i", "em"}
                    else ""
                )
                text = _own_text(child, style)
                parts.append(mark_text(text, style) if style and text else text)
    return "".join(parts)


def _cell_text(cell: Tag) -> str:
    return " ".join(cell.get_text(" ", strip=True).split())


def extract_html_string(html: str, *, source_name: str = "") -> Extraction:
    try:
        from bs4 import XMLParsedAsHTMLWarning

        warnings.filterwarnings("ignore", category=XMLParsedAsHTMLWarning)
    except Exception:
        pass
    soup = BeautifulSoup(html, "lxml")
    for tag in soup.find_all(_SKIP):
        tag.decompose()
    for tag in soup.find_all(["nav"]):
        tag.decompose()
    # role=navigation is markup, not content.
    for tag in soup.find_all(attrs={"role": "navigation"}):
        tag.decompose()

    root = soup.body or soup
    blocks: list[Block] = []
    warnings: list[str] = []
    def add(kind: str, text: str, level: int = 0) -> None:
        text = " ".join(text.replace("\xa0", " ").split())
        if not text:
            return
        # Many generated pages repeat a title immediately in the body.  Do not
        # deduplicate too aggressively: identical paragraphs can be legitimate.
        add_block(blocks, kind, text, level)

    def handle_table(tbl: Tag) -> None:
        rows: list[list[str]] = []
        for tr in tbl.find_all("tr"):
            cells = tr.find_all(["th", "td"], recursive=False)
            if not cells:
                continue
            rows.append([_cell_text(c) for c in cells])
        if not rows:
            return
        has_header = bool(tbl.find("thead")) or bool(
            rows and all(_is_header_cell(c) for c in tbl.find("tr").find_all(["th", "td"], recursive=False))
        )
        blocks.extend(table_to_blocks(rows, has_header=has_header))

    def _is_header_cell(cell: Tag) -> bool:
        return cell.name == "th"

    def walk_list(el: Tag, ordered: bool, level: int) -> None:
        direct_items = [c for c in el.children if isinstance(c, Tag) and c.name == "li"]
        for index, li in enumerate(direct_items, 1):
            parts: list[str] = []
            for child in li.children:
                if isinstance(child, NavigableString):
                    parts.append(str(child))
                elif isinstance(child, Tag):
                    if child.name in {"ul", "ol", "table"}:
                        continue
                    if child.name == "br":
                        parts.append("\n")
                    else:
                        parts.append(child.get_text())
            text = "".join(parts).strip()
            marker = f"{index}. " if ordered else "• "
            if text:
                add("list_item", marker + " ".join(text.split()))
            for nested in li.find_all(["ul", "ol"], recursive=False):
                walk_list(nested, nested.name == "ol", level + 1)

    def walk(node: Tag, *, in_quote: bool = False, list_level: int = 0) -> None:
        for child in node.children:
            if not isinstance(child, Tag):
                continue
            name = child.name.lower()
            if name in _SKIP:
                continue
            if name in _HEADINGS:
                add("heading", child.get_text(" ", strip=True), int(name[1]))
            elif name == "p":
                text = " ".join(_own_text(child).split())
                add("quote" if in_quote else "paragraph", text)
            elif name in ("ul", "ol"):
                walk_list(child, name == "ol", list_level + 1)
            elif name == "li":
                # An li outside a recognised list (unusual HTML).
                text = _own_text(child).strip()
                add("list_item", "• " + " ".join(text.split()))
            elif name == "blockquote":
                for sub in child.children:
                    if isinstance(sub, Tag) and sub.name == "p":
                        add("quote", sub.get_text(" ", strip=True))
                    elif isinstance(sub, Tag) and sub.name in _HEADINGS:
                        add("quote", sub.get_text(" ", strip=True))
                    elif isinstance(sub, Tag) and sub.name in _CONTAINERS:
                        walk(sub, in_quote=True, list_level=list_level)
                raw = _own_text(child).strip()
                direct_text = " ".join(p.get_text(" ", strip=True) for p in child.find_all("p", recursive=False))
                if not direct_text and not child.find(_CONTAINERS) and not child.find(["p", "ul", "ol", "table"]):
                    add("quote", raw)
            elif name == "pre":
                for line in _own_text(child).splitlines():
                    if line.strip():
                        add("verse", line.rstrip())
            elif name == "table":
                handle_table(child)
            elif name == "br":
                continue
            elif name == "img":
                alt = (child.get("alt") or "").strip()
                if alt:
                    add("paragraph", alt)
            elif name == "hr":
                continue
            elif name in ("dt",):
                add("paragraph", child.get_text(" ", strip=True))
            elif name in ("dd",):
                add("paragraph", child.get_text(" ", strip=True))
            elif name in ("figcaption", "caption"):
                add("paragraph", child.get_text(" ", strip=True))
            elif name in ("td", "th", "tr", "thead", "tbody", "tfoot"):
                continue
            elif name in _CONTAINERS or name in ("p",):
                walk(child, in_quote=in_quote, list_level=list_level)
            else:
                # Unknown inline or block element: descend only if it contains
                # block-level content; otherwise its text belongs to a parent.
                if child.find([*_HEADINGS, "p", "ul", "ol", "blockquote", "pre", "table", "div", "section"]):
                    walk(child, in_quote=in_quote, list_level=list_level)
                else:
                    text = child.get_text(" ", strip=True)
                    if text:
                        add("quote" if in_quote else "paragraph", text)

    walk(root)
    if not blocks:
        text = root.get_text(" ", strip=True)
        if text:
            add_block(blocks, "paragraph", text)
    if not blocks:
        warnings.append("HTML не содержит текста")
    return Extraction(blocks=blocks, warnings=warnings)


def extract_html(path: Path) -> Extraction:
    from .text import read_text_auto

    text, encoding, warnings = read_text_auto(path)
    result = extract_html_string(text, source_name=path.name)
    result.warnings = warnings + result.warnings
    return result
