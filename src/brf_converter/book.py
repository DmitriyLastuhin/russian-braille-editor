from __future__ import annotations

from .braille import translate_lines
from .layout import wrap_brf
from .models import Block, ConversionOptions


def append_table_of_contents(
    lines: list[str],
    blocks: list[Block],
    translated_lines: list[str],
    heading_positions: list[tuple[int, int]],
    options: ConversionOptions,
) -> tuple[list[str], list[str]]:
    """Append a contents list built from headings; it lives at the end, like
    the contents section of a Russian braille book.  Returns lines and
    liblouis warning messages."""

    if not heading_positions:
        return lines, []
    pages: dict[int, int] = {}
    capacity = max(1, options.lines_per_page - 1)
    if options.page_numbers:
        pages = {
            block_index: line_index // capacity + 1
            for block_index, line_index in heading_positions
        }

    entries: list[tuple[int, int]] = []
    for block_index, _ in heading_positions:
        block = blocks[block_index]
        if block.kind != "heading" or not translated_lines[block_index].strip():
            continue
        indent_level = min(max(block.level - 1, 0), 4)
        entries.append((block_index, indent_level))

    if not entries:
        return lines, []
    texts = ["Оглавление", *[blocks[block_index].text for block_index, _ in entries]]
    translated, messages = translate_lines(texts, capital_mode=options.capital_mode)
    if len(translated) != len(texts):
        return lines, messages + [
            "не удалось перевести оглавление; оно не добавлено"
        ]
    title_braille = translated[0]
    warnings: list[str] = []
    page_numbers = [pages.get(block_index) for block_index, _ in entries]
    number_braille: dict[int, str] = {}
    if options.page_numbers:
        wanted = sorted({n for n in page_numbers if n is not None})
        if wanted:
            numbers, messages2 = translate_lines(
                [str(n) for n in wanted], capital_mode=options.capital_mode
            )
            warnings.extend(messages2)
            if len(numbers) == len(wanted):
                number_braille = dict(zip(wanted, numbers))

    if options.heading_separators and lines and lines[-1] != "-" * options.width:
        lines.append("-" * options.width)
    lines.extend(wrap_brf(title_braille, width=options.width))
    for index, (block_index, level) in enumerate(entries, 1):
        entry = translated_lines[block_index]
        if options.page_numbers:
            number = number_braille.get(page_numbers[index - 1])
            if number:
                entry += " - " + number
        prefix = "  " * level
        lines.extend(
            wrap_brf(
                entry,
                width=options.width,
                first_prefix=prefix,
                continuation_prefix=prefix,
            )
        )
    return lines, warnings


def paginate_lines(
    lines: list[str],
    *,
    width: int,
    lines_per_page: int,
    capital_mode: str = "literary",
) -> tuple[str, list[str]]:
    """Build page-numbered BRF pages separated by form feeds.

    Page numbers are placed at the outer edge: odd pages on the right, even
    pages on the left. One line at the top of each page is reserved for the
    number.
    """

    if lines_per_page < 3:
        raise ValueError("число строк на странице должно быть не меньше 3")
    capacity = lines_per_page - 1
    page_chunks = [
        lines[start:start + capacity] for start in range(0, len(lines), capacity)
    ]
    if not page_chunks:
        return "", []
    numbers, messages = translate_lines(
        [str(number) for number in range(1, len(page_chunks) + 1)],
        capital_mode=capital_mode,
    )
    if len(numbers) != len(page_chunks):
        raise ValueError("не удалось перевести номера страниц")
    pages: list[str] = []
    for number, chunk in zip(numbers, page_chunks):
        header = number.rjust(width) if len(pages) % 2 == 0 else number
        pages.append("\r\n".join([header, *chunk]) + "\r\n")
    return "\f".join(pages), messages
