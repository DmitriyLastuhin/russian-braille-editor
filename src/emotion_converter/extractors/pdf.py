from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path

from ..models import Block, Extraction
from .common import add_block


_PAGE_NUMBER_RE = re.compile(
    r"^(?:(?:стр(?:аница)?|page|p\.)\s*\.?\s*)?"
    r"(?:\d{1,4}|[ivxlcdm]{1,10})"
    r"(?:\s*(?:из|of|/|-|–|—)\s*(?:\d{1,4}|[ivxlcdm]{1,10}))?$",
    re.IGNORECASE,
)


@dataclass
class _Line:
    text: str
    x0: float
    y0: float
    x1: float
    y1: float
    size: float
    bold: bool
    block_id: int = 0

    @property
    def cx(self) -> float:
        return (self.x0 + self.x1) / 2

    @property
    def cy(self) -> float:
        return (self.y0 + self.y1) / 2


@dataclass
class _Block:
    lines: list[_Line]

    @property
    def x0(self) -> float:
        return min(line.x0 for line in self.lines)

    @property
    def y0(self) -> float:
        return min(line.y0 for line in self.lines)

    @property
    def x1(self) -> float:
        return max(line.x1 for line in self.lines)

    @property
    def y1(self) -> float:
        return max(line.y1 for line in self.lines)

    @property
    def cy(self) -> float:
        return (self.y0 + self.y1) / 2

    @property
    def text(self) -> str:
        return " ".join(line.text for line in self.lines)

    @property
    def size(self) -> float:
        total = sum(len(line.text.strip()) for line in self.lines)
        if total == 0:
            return 0
        return sum(line.size * len(line.text.strip()) for line in self.lines) / total

    @property
    def bold_ratio(self) -> float:
        total = sum(len(line.text.strip()) for line in self.lines)
        if total == 0:
            return 0
        bold = sum(len(line.text.strip()) for line in self.lines if line.bold)
        return bold / total


def _line_key(text: str) -> str:
    return re.sub(r"\d+", "#", " ".join(text.split())).casefold()


def _extract_page_lines(page) -> list[_Line]:
    data = page.get_text("dict")
    result: list[_Line] = []
    for block_no, block in enumerate(data.get("blocks", [])):
        if block.get("type") != 0:
            continue
        for line in block.get("lines", []):
            spans = line.get("spans", [])
            text = "".join(span.get("text", "") for span in spans)
            if not text.strip():
                continue
            weights = [max(1, len(span.get("text", "").strip())) for span in spans]
            size = sum(float(span.get("size", 0)) * w for span, w in zip(spans, weights)) / max(
                1, sum(weights)
            )
            flags = 0
            for span in spans:
                flags |= int(span.get("flags", 0))
            x0, y0, x1, y1 = line.get("bbox", (0, 0, 0, 0))
            result.append(
                _Line(
                    text=" ".join(text.split()),
                    x0=float(x0),
                    y0=float(y0),
                    x1=float(x1),
                    y1=float(y1),
                    size=size,
                    bold=bool(flags & 16),
                    block_id=block_no,
                )
            )
    return result


def _is_page_number(text: str) -> bool:
    return bool(_PAGE_NUMBER_RE.match(" ".join(text.split())))


def _remove_running_heads(
    pages: list[list[_Line]], page_heights: list[float]
) -> list[list[_Line]]:
    if not pages:
        return pages
    n_pages = len(pages)
    counts: dict[str, set[int]] = defaultdict(set)
    for page_no, (lines, height) in enumerate(zip(pages, page_heights)):
        for line in lines:
            in_band = line.y1 <= height * 0.10 or line.y0 >= height * 0.90
            if in_band:
                counts[_line_key(line.text)].add(page_no)

    threshold = max(2, math.ceil(n_pages * 0.4)) if n_pages >= 2 else 2
    repeated = {key for key, page_set in counts.items() if len(page_set) >= threshold}
    cleaned: list[list[_Line]] = []
    for lines, height in zip(pages, page_heights):
        kept: list[_Line] = []
        for line in lines:
            in_band = line.y1 <= height * 0.10 or line.y0 >= height * 0.90
            key = _line_key(line.text)
            if in_band and _is_page_number(line.text):
                continue
            if in_band and key in repeated:
                continue
            kept.append(line)
        cleaned.append(kept)
    return cleaned


def _make_blocks(lines: list[_Line]) -> list[_Block]:
    """Group lines by their PyMuPDF block identity."""

    groups: dict[int, list[_Line]] = {}
    for line in lines:
        groups.setdefault(line.block_id, []).append(line)
    return [
        _Block(sorted(group, key=lambda l: (l.y0, l.x0)))
        for group in groups.values()
        if group
    ]


def _find_gutter(blocks: list[_Block], page_width: float) -> tuple[float, float] | None:
    """Find a vertical gutter between narrow text blocks."""

    if len(blocks) < 3:
        return None
    narrow = [b for b in blocks if (b.x1 - b.x0) < page_width * 0.62]
    if len(narrow) < 2:
        return None
    intervals = sorted((b.x0, b.x1) for b in narrow)
    merged: list[list[float]] = []
    for start, end in intervals:
        if not merged or start > merged[-1][1]:
            merged.append([start, end])
        else:
            merged[-1][1] = max(merged[-1][1], end)
    best: tuple[float, float] | None = None
    for (_, left_end), (right_start, _) in zip(merged, merged[1:]):
        gap = right_start - left_end
        if gap > max(12.0, page_width * 0.025):
            if best is None or gap > best[1] - best[0]:
                best = (left_end, right_start)
    return best


def _order_blocks(blocks: list[_Block], page_width: float) -> list[_Block]:
    """Order blocks top-to-bottom, column-by-column for two-column pages."""

    gutter = _find_gutter(blocks, page_width)
    if gutter is None:
        return sorted(blocks, key=lambda b: (b.y0, b.x0))

    gx0, gx1 = gutter
    spanning = [b for b in blocks if b.x0 < gx1 and b.x1 > gx0]
    left = [b for b in blocks if b.x1 <= gx0 and b not in spanning]
    right = [b for b in blocks if b.x0 >= gx1 and b not in spanning]
    if not left or not right:
        return sorted(blocks, key=lambda b: (b.y0, b.x0))

    spanning.sort(key=lambda b: (b.y0, b.x0))
    left.sort(key=lambda b: (b.y0, b.x0))
    right.sort(key=lambda b: (b.y0, b.x0))
    result: list[_Block] = []
    used_left: set[int] = set()
    used_right: set[int] = set()
    for span in spanning:
        for i, b in enumerate(left):
            if i not in used_left and b.cy < span.y0:
                result.append(b)
                used_left.add(i)
        for i, b in enumerate(right):
            if i not in used_right and b.cy < span.y0:
                result.append(b)
                used_right.add(i)
        result.append(span)
    for i, b in enumerate(left):
        if i not in used_left:
            result.append(b)
    for i, b in enumerate(right):
        if i not in used_right:
            result.append(b)
    return result


def _join_block_lines(block: _Block) -> str:
    lines = sorted(block.lines, key=lambda l: (l.y0, l.x0))
    if not lines:
        return ""
    text = lines[0].text.strip()
    for line in lines[1:]:
        nxt = line.text.strip()
        if not nxt:
            continue
        if (
            text.endswith(("-", "\u00ad"))
            and len(text) >= 2
            and text[-2].isalpha()
            and nxt[:1].islower()
        ):
            text = text[:-1] + nxt
        else:
            text += " " + nxt
    return " ".join(text.split())


def extract_pdf(path: Path) -> Extraction:
    try:
        import pymupdf
    except ImportError as exc:  # pragma: no cover
        raise RuntimeError("Для PDF нужен PyMuPDF") from exc

    doc = pymupdf.open(str(path))
    if doc.needs_pass:
        doc.close()
        raise ValueError("PDF защищён паролем")
    pages_lines: list[list[_Line]] = []
    page_heights: list[float] = []
    page_widths: list[float] = []
    try:
        for page in doc:
            pages_lines.append(_extract_page_lines(page))
            page_heights.append(float(page.rect.height))
            page_widths.append(float(page.rect.width))
    finally:
        doc.close()

    if not any(pages_lines):
        raise ValueError(
            "в PDF не найден текстовый слой. Сканы и изображения без OCR не поддерживаются"
        )
    pages_lines = _remove_running_heads(pages_lines, page_heights)

    weights: Counter[float] = Counter()
    all_blocks: list[list[_Block]] = []
    for lines, width in zip(pages_lines, page_widths):
        blocks = _make_blocks(lines)
        blocks = _order_blocks(blocks, width)
        all_blocks.append(blocks)
        for block in blocks:
            # rounded to a half-point; approximate body font size.
            size_bucket = round(block.size * 2) / 2
            weights[size_bucket] += sum(len(line.text) for line in block.lines)

    body_size = weights.most_common(1)[0][0] if weights else 10.0
    blocks_out: list[Block] = []
    warnings: list[str] = []
    for page_no, page_blocks in enumerate(all_blocks, 1):
        seen_page_blocks: set[str] = set()
        for block in page_blocks:
            text = _join_block_lines(block)
            if not text:
                continue
            # Drop exact repeated text inside one page (hidden duplicates).
            key = " ".join(text.split()).casefold()
            if key in seen_page_blocks and len(key) > 25:
                continue
            seen_page_blocks.add(key)

            size = block.size
            bold = block.bold_ratio > 0.65
            short = len(text) <= 180
            terminal_punct = text.rstrip().endswith((".", "!", "?", ";", ":", ","))
            is_heading = (
                short
                and not terminal_punct
                and (
                    size >= body_size * 1.15
                    or (bold and size >= body_size * 0.95 and len(text) <= 110)
                )
            )
            if is_heading:
                if size >= body_size * 1.5:
                    level = 1
                elif size >= body_size * 1.2 or bold:
                    level = 2
                else:
                    level = 3
                add_block(blocks_out, "heading", text, level)
            else:
                kind = "verse" if len(block.lines) == 1 and _looks_like_short_verse(text) else "paragraph"
                add_block(blocks_out, kind, text)

    if pages_lines and not blocks_out:
        warnings.append("PDF содержит только служебные/пустые блоки")
    return Extraction(blocks=blocks_out, warnings=warnings)


def _looks_like_short_verse(text: str) -> bool:
    # Kept intentionally conservative: PDF blocks with one short line are
    # usually headings or captions, not verse.  Poetry line breaks are kept
    # only when extraction already produced separate short blocks.
    return False
