from __future__ import annotations

import re

from ..emphasis import parse_marked
from ..models import Block

_BULLET_RE = re.compile(r"^\s*(?:[•●▪◦‣·]|[-–—])\s+")
_NUM_RE = re.compile(r"^\s*\d{1,4}[.)]\s+")
_LETTER_RE = re.compile(r"^\s*[А-Яа-яA-Za-z][.)]\s+")


def add_block(
    blocks: list[Block],
    kind: str,
    text: str,
    level: int = 0,
) -> None:
    """Append a block after stripping harmless surrounding whitespace."""

    text = text.replace("\x00", "").strip()
    if not text:
        return
    if kind == "heading" and level <= 0:
        level = 1
    text, emphasis = parse_marked(text)
    blocks.append(Block(kind=kind, text=text, level=level, emphasis=emphasis))


def normalize_bullet(text: str) -> str:
    """Make auto-generated list markers predictable for Braille translation."""

    text = text.strip()
    text = re.sub(r"^\s*[•●▪◦‣·]\s*", "• ", text)
    return text


def looks_like_list_item(text: str) -> bool:
    return bool(_BULLET_RE.match(text) or _NUM_RE.match(text) or _LETTER_RE.match(text))


def list_marker_prefix(text: str) -> str:
    """Return a bullet/number marker if the text already carries one."""

    m = _BULLET_RE.match(text)
    if m:
        return "• "
    return ""


def table_to_blocks(
    rows: list[list[str]],
    *,
    has_header: bool = True,
    caption: str = "",
) -> list[Block]:
    """Linearize a table into short, readable blocks.

    With a header row each body cell is preceded by its column name, for
    example: «Цена — 100». A table without a header is described row by row.
    """

    blocks: list[Block] = []
    cleaned = [[c.strip().replace("\n", " ") for c in row] for row in rows]
    cleaned = [row for row in cleaned if any(cell for cell in row)]
    if not cleaned:
        return blocks

    if caption.strip():
        add_block(blocks, "heading", caption, 2)

    header: list[str] | None = None
    body = cleaned
    if has_header and len(cleaned) >= 2:
        header = cleaned[0]
        body = cleaned[1:]
        # A single empty header cell should not hide the column name below.
        header = [h or f"Столбец {i + 1}" for i, h in enumerate(header)]
        add_block(blocks, "table_row", "Таблица. " + " | ".join(h for h in header if h))
    elif has_header and len(cleaned) == 1:
        add_block(blocks, "table_row", " | ".join(c for c in cleaned[0] if c))
        return blocks

    for row_number, row in enumerate(body, 1):
        cells = [c for c in row]
        nonempty = [c for c in cells if c]
        if not nonempty:
            continue
        if header:
            parts: list[str] = []
            for i, cell in enumerate(cells):
                if not cell:
                    continue
                label = header[i] if i < len(header) else f"Столбец {i + 1}"
                if cell.casefold() == label.casefold():
                    parts.append(cell)
                else:
                    parts.append(f"{label} — {cell}")
            add_block(blocks, "table_row", "; ".join(parts) + ".")
        else:
            if len(nonempty) == 1:
                add_block(blocks, "table_row", nonempty[0])
            else:
                add_block(
                    blocks,
                    "table_row",
                    f"Строка {row_number}. " + "; ".join(cells) + ".",
                )
    return blocks


def split_on_formfeeds(text: str) -> list[str]:
    return [part for part in text.split("\f") if part.strip()]
