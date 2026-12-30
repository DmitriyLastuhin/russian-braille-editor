from __future__ import annotations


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
