from __future__ import annotations

import re

from .models import Block, ConversionOptions


def _hard_split(word: str, available: int) -> list[str]:
    if available <= 0:
        raise ValueError("available width must be positive")
    return [word[i : i + available] for i in range(0, len(word), available)]


def wrap_brf(
    text: str,
    *,
    width: int = 40,
    first_prefix: str = "",
    continuation_prefix: str = "",
    hyphen_positions: set[int] | None = None,
) -> list[str]:
    """Wrap translated BRF ASCII text.

    If ``hyphen_positions`` is supplied (cell indices where a new syllable
    starts), a word that must be split can instead end at a dictionary
    hyphenation point with a Braille hyphen sign (dots 36).
    """

    if width < 8:
        raise ValueError("width must be at least 8 Braille cells")
    if len(first_prefix) >= width or len(continuation_prefix) >= width:
        raise ValueError("indent must be shorter than line width")

    words = list(re.finditer(r"\S+", text))
    if not words:
        return []

    lines: list[str] = []
    prefix = first_prefix
    line = prefix
    for match in words:
        word = match.group(0)
        word_start = match.start()
        offset = 0
        while offset < len(word):
            remaining = word[offset:]
            has_content = len(line) > len(prefix)
            separator = 1 if has_content else 0
            room = width - len(line) - separator

            if len(remaining) <= room:
                if has_content:
                    line += " "
                line += remaining
                break

            # Первая строка абзаца короче из-за отступа, но следующая
            # начинается от поля. Если слово целиком помещается туда, его
            # нельзя разрывать только из-за красной строки: особенно это
            # важно для чисел, которые по ГОСТ Р 58511-2019 (6.2.2) не
            # разрываются переносом. Сначала переносим слово на следующую
            # строку и уже там пробуем перенос по слогам.
            if not has_content and len(continuation_prefix) < len(prefix):
                prefix = continuation_prefix
                line = prefix
                continue

            break_at = None
            if hyphen_positions and room >= 2:
                limit = word_start + offset + room - 1
                allowed = [
                    pos for pos in hyphen_positions
                    if word_start + offset < pos <= limit < match.end()
                ]
                if allowed:
                    break_at = max(allowed) - (word_start + offset)

            if break_at is not None:
                if has_content:
                    line += " "
                line += remaining[:break_at] + "-"
                lines.append(line.rstrip())
                prefix = continuation_prefix
                line = prefix
                offset += break_at
                continue

            # The word does not fit and cannot be hyphenated here.  If the
            # current line has content, try it on a fresh line first.
            if has_content:
                lines.append(line.rstrip())
                prefix = continuation_prefix
                line = prefix
                continue

            # On a fresh line, a word longer than the line has to be split.
            # There is no useful hyphenation point in the available room.
            if room <= 0:
                raise ValueError("indent must be shorter than line width")
            line += remaining[:room]
            lines.append(line.rstrip())
            offset += room
            prefix = continuation_prefix
            line = prefix

    if len(line) > len(prefix) or (line and line.strip()):
        lines.append(line.rstrip())

    # No accidental empty lines, no overlong lines.  This is deliberately an
    # assertion: the formatter is not allowed to silently emit a broken BRF.
    assert all(lines)
    assert all(len(line) <= width for line in lines)
    return lines


def render_brf(
    blocks: list[Block],
    translated_lines: list[str],
    options: ConversionOptions,
    hyphen_lines: list[set[int]] | None = None,
    heading_positions: list[tuple[int, int]] | None = None,
) -> list[str]:
    """Combine translated blocks into the final no-blank-line BRF layout."""

    if len(blocks) != len(translated_lines):
        raise ValueError("blocks and translated lines must have equal length")
    if hyphen_lines is not None and len(hyphen_lines) != len(blocks):
        raise ValueError("blocks and hyphen lines must have equal length")

    width = options.width
    indent = " " * options.paragraph_indent
    heading_levels = [b.level for b in blocks if b.kind == "heading" and b.text]
    min_heading_level = min(heading_levels) if heading_levels else None

    out: list[str] = []
    previous_was_separator = False
    for block_index, (block, translated) in enumerate(zip(blocks, translated_lines)):
        if not translated:
            continue
        marks = None if block.kind == "heading" or hyphen_lines is None else hyphen_lines[block_index]

        if block.kind == "heading" and options.heading_separators:
            should_separate = True
            if options.top_level_only_separators and min_heading_level is not None:
                should_separate = block.level == min_heading_level
            if should_separate and not previous_was_separator:
                out.append("-" * width)
                previous_was_separator = True

        if block.kind == "heading" and heading_positions is not None:
            heading_positions.append((block_index, len(out)))

        if block.kind == "heading":
            wrapped = wrap_brf(translated, width=width)
        elif block.kind == "paragraph":
            wrapped = wrap_brf(
                translated, width=width, first_prefix=indent, continuation_prefix="",
                hyphen_positions=marks,
            )
        elif block.kind == "quote":
            wrapped = wrap_brf(
                translated, width=width, first_prefix=indent, continuation_prefix=indent,
                hyphen_positions=marks,
            )
        elif block.kind == "list_item":
            wrapped = wrap_brf(
                translated, width=width, first_prefix=indent, continuation_prefix=indent,
                hyphen_positions=marks,
            )
        elif block.kind == "verse":
            wrapped = wrap_brf(
                translated, width=width, first_prefix=indent, continuation_prefix="    ",
                hyphen_positions=marks,
            )
        elif block.kind == "footnote":
            wrapped = wrap_brf(
                translated, width=width, first_prefix="", continuation_prefix=indent,
                hyphen_positions=marks,
            )
        elif block.kind == "table_row":
            wrapped = wrap_brf(
                translated, width=width, first_prefix=indent, continuation_prefix=indent,
                hyphen_positions=marks,
            )
        else:
            wrapped = wrap_brf(translated, width=width, hyphen_positions=marks)

        out.extend(wrapped)
        if wrapped:
            previous_was_separator = False

    return out


def render_clean_text(blocks: list[Block]) -> str:
    """Plain UTF-8 companion text: one logical block per line, no blanks."""

    lines = [block.text.strip() for block in blocks if block.text.strip()]
    return "\n".join(lines) + ("\n" if lines else "")


_BULLET_PREFIX_RE = re.compile(r"^\s*[•●▪◦‣·]\s*")


def render_emotion_text(blocks: list[Block], options: ConversionOptions) -> str:
    """Plain text prepared for the eMotion built-in text-to-Braille translator.

    The device applies its own Russian literary translation to TXT files.  This
    representation is designed around that:

    - UTF-8 without BOM is written by the caller;
    - Windows CRLF line endings;
    - one blank cell at the start of each ordinary paragraph (two can be
      selected for a "large paragraph" per GOST R 58511-2019);
    - bullet glyphs are omitted because the eMotion translates them to
      unintended cells; list items remain indented lines;
    - spaces after commas are omitted, otherwise eMotion inserts a blank cell
      after the comma cell; the literary Russian rule has no such blank cell;
    - in "literary" mode the text is lower-cased so that the built-in
      translator does not add capital signs.  In "detailed" mode the original
      case is preserved and eMotion marks capitals with dot 45.
    """

    indent = " " * options.paragraph_indent
    out: list[str] = []
    for block in blocks:
        text = block.text.strip()
        if not text:
            continue
        # Plain-text importers also represent bullet lines as ordinary
        # paragraphs, so remove a leading bullet glyph regardless of block kind.
        text = _BULLET_PREFIX_RE.sub("", text).strip()
        # Merged document structures can leave bullet glyphs inside a block.
        # eMotion turns them into stray signs, so remove every occurrence.
        text = re.sub(r"[ \t]*[•●▪◦‣·][ \t]*", " ", text).strip()
        text = re.sub(r"[ \t]{2,}", " ", text)
        # In Braille, commas and semicolons never have a following blank cell.
        # For a number list, however, eMotion needs a non-printing boundary to
        # end the numeric mode, emit dot 6 before the separator and start a new
        # digit sign for the next number.  A word joiner does this without
        # producing the unwanted blank cell that a regular space produces.
        # GOST 6.5.2: the number and paragraph signs stand directly before
        # the digit sign, without a space.  Print typography usually puts a
        # space after № or §, and eMotion keeps it unless we remove it here.
        text = re.sub(r"([№§])[ \t]+(?=[№§\d])", r"\1", text)
        text = re.sub(r"(?<=\d),[ \t]+(?=\d)", ",\u2060", text)
        text = re.sub(r"(?<=\d);[ \t]+(?=\d)", ";\u2060", text)
        # All other spaces after commas and semicolons are simply omitted.
        text = re.sub(r",[ \t]+", ",", text)
        text = re.sub(r";[ \t]+", ";", text)
        if options.capital_mode == "literary":
            text = text.lower()
        if block.kind == "heading":
            out.append(text)
        else:
            out.append(indent + text)
    return "\r\n".join(out) + ("\r\n" if out else "")
