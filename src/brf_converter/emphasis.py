from __future__ import annotations

from difflib import SequenceMatcher


_OPEN = {"italic": "\ue000", "bold": "\ue001"}
_CLOSE = {"italic": "\ue002", "bold": "\ue003"}
_TOKENS = {
    _OPEN["italic"]: ("open", "italic"),
    _OPEN["bold"]: ("open", "bold"),
    _CLOSE["italic"]: ("close", "italic"),
    _CLOSE["bold"]: ("close", "bold"),
}


def mark_text(text: str, style: str) -> str:
    """Wrap text with normalizer-safe emphasis markers."""

    return _OPEN[style] + text + _CLOSE[style]


def decorate_spans(
    text: str,
    spans: list[tuple[int, int, str]] | tuple[tuple[int, int, str], ...],
) -> str:
    """Insert private-use markers around emphasis spans.

    Spans use ``(start, end, style)`` offsets in ``text`` and must not overlap.
    The markers survive our inline normalizer, so spans can be remapped after
    whitespace cleanup by calling :func:`parse_marked`.
    """

    if not spans:
        return text
    ordered = sorted(spans)
    out: list[str] = []
    previous = 0
    for start, end, style in ordered:
        if style not in _OPEN:
            raise ValueError(f"unknown emphasis style: {style!r}")
        if start < previous or end <= start or end > len(text):
            raise ValueError("emphasis spans must be sorted, non-overlapping and in range")
        out.append(text[previous:start])
        out.append(_OPEN[style])
        out.append(text[start:end])
        out.append(_CLOSE[style])
        previous = end
    out.append(text[previous:])
    return "".join(out)


def parse_marked(marked: str) -> tuple[str, list[tuple[int, int, str]]]:
    """Remove private-use markers and return clean text plus emphasis spans."""

    out: list[str] = []
    opened: dict[str, int] = {}
    spans: list[tuple[int, int, str]] = []
    for ch in marked:
        token = _TOKENS.get(ch)
        if token is None:
            out.append(ch)
            continue
        action, style = token
        if action == "open":
            opened[style] = len(out)
        else:
            start = opened.pop(style, None)
            if start is not None and len(out) > start:
                spans.append((start, len(out), style))
    spans.sort()
    return "".join(out), spans


def remap_spans(
    old_text: str,
    new_text: str,
    spans: list[tuple[int, int, str]] | tuple[tuple[int, int, str], ...],
) -> list[tuple[int, int, str]]:
    """Перенести пометки курсива и жирного на изменённый текст.

    Границы абзаца сопоставляются по символьному выравниванию старых и новых
    строк.  Пробелы по краям пометки отбрасываются, а пометки, которые после
    исправления исчезли, пропускаются.
    """

    if not spans:
        return []
    if old_text == new_text:
        return list(spans)

    matcher = SequenceMatcher(None, old_text, new_text, autojunk=False)
    mapping: list[int | None] = [None] * (len(old_text) + 1)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            for offset in range(i2 - i1 + 1):
                mapping[i1 + offset] = j1 + offset
        elif tag == "replace":
            old_length = i2 - i1
            new_length = j2 - j1
            for offset in range(old_length + 1):
                if old_length:
                    mapping[i1 + offset] = j1 + round(offset * new_length / old_length)
                else:
                    mapping[i1 + offset] = j1
        elif tag == "delete":
            for position in range(i1, i2 + 1):
                mapping[position] = j1
        elif tag == "insert" and mapping[i1] is None:
            mapping[i1] = j1

    mapping[0] = mapping[0] if mapping[0] is not None else 0
    mapping[-1] = mapping[-1] if mapping[-1] is not None else len(new_text)

    result: list[tuple[int, int, str]] = []
    last_end = 0
    for start, end, style in sorted(spans):
        if start < 0 or end > len(old_text) or end <= start:
            continue
        new_start = mapping[start] if mapping[start] is not None else 0
        new_end = mapping[end] if mapping[end] is not None else len(new_text)
        new_start = max(0, min(new_start, len(new_text)))
        new_end = max(0, min(new_end, len(new_text)))
        while new_start < new_end and new_text[new_start].isspace():
            new_start += 1
        while new_end > new_start and new_text[new_end - 1].isspace():
            new_end -= 1
        if new_start < last_end:
            new_start = last_end
        if new_end > new_start:
            result.append((new_start, new_end, style))
            last_end = new_end
    return result


def decorate_with_braille_markers(
    text: str, spans: list[tuple[int, int, str]] | tuple[tuple[int, int, str], ...]
) -> str:
    """Insert already-translated Braille style indicators into source text.

    Liblouis passes Unicode Braille pattern characters through unchanged, and
    the final BRF display table converts them to ordinary BRF ASCII.  This
    deliberately mirrors the indicators GOST defines for italic and bold.
    """

    if not spans:
        return text
    ordered = sorted(spans)
    out: list[str] = []
    previous = 0
    for start, end, style in ordered:
        if style not in {"italic", "bold"}:
            raise ValueError(f"unknown emphasis style: {style!r}")
        if start < previous or end <= start or end > len(text):
            raise ValueError("emphasis spans must be sorted, non-overlapping and in range")
        marker = "\u2838" if style == "italic" else "\u283b"
        out.append(text[previous:start])
        out.append(marker)
        out.append(text[start:end])
        out.append(marker)
        previous = end
    out.append(text[previous:])
    return "".join(out)
