from __future__ import annotations

import ctypes
import os
import re
from bisect import bisect_left
from pathlib import Path

from .paths import liblouis_bin, liblouis_tables
from .russian_rules import (
    confirmed_phone_numbers,
    phone_number_sign_fix,
    prepare_source_text,
)


_WORD_RE = re.compile(r"[А-Яа-яЁё]+")
_TABLES = {
    "literary": "ru-litbrl.ctb",
    "detailed": "ru-litbrl-detailed.utb",
}


class HyphenationError(RuntimeError):
    """The bundled liblouis cannot hyphenate Russian text."""


def _library():
    dll = liblouis_bin().with_name("liblouis.dll")
    if not dll.is_file():
        raise HyphenationError(f"не найден liblouis: {dll}")
    try:
        lib = ctypes.CDLL(str(dll))
    except OSError as exc:
        raise HyphenationError(f"не удалось загрузить liblouis: {exc}") from exc
    if lib.lou_charSize() != 4:
        raise HyphenationError("неподдерживаемая разрядность liblouis")

    lib.lou_hyphenate.argtypes = [
        ctypes.c_char_p,
        ctypes.POINTER(ctypes.c_uint32),
        ctypes.c_int,
        ctypes.c_char_p,
        ctypes.c_int,
    ]
    lib.lou_hyphenate.restype = ctypes.c_int
    lib.lou_dotsToChar.argtypes = [
        ctypes.c_char_p,
        ctypes.POINTER(ctypes.c_uint32),
        ctypes.POINTER(ctypes.c_uint32),
        ctypes.c_int,
        ctypes.c_int,
    ]
    lib.lou_dotsToChar.restype = ctypes.c_int
    lib.lou_translatePrehyphenated.restype = ctypes.c_int
    return lib


def hyphen_positions(
    source_lines: list[str],
    translated_lines: list[str],
    *,
    capital_mode: str = "literary",
) -> tuple[list[set[int]], list[str]]:
    """Return break positions in translated lines, using liblouis hyphenation.

    A position is the index of the first cell of the next syllable.  The caller
    may break the line just before it and append a Braille hyphen sign (dots
    36); spaces after a punctuation mark do not prevent hyphenation.
    """

    if len(source_lines) != len(translated_lines):
        raise ValueError("source_lines and translated_lines must have equal length")
    if not source_lines:
        return [], []
    table_name = _TABLES.get(capital_mode)
    if table_name is None:
        raise ValueError(f"unknown capital mode: {capital_mode!r}")

    tables = liblouis_tables()
    table = tables / table_name
    hyphen_table = tables / "hyph_ru.dic"
    if not table.is_file() or not hyphen_table.is_file():
        return [set() for _ in source_lines], ["не найден русский словарь переносов"]

    # liblouis resolves include files through this variable in the CLI.  The C
    # library uses the same variable when it compiles the table.
    os.environ["LOUIS_TABLEPATH"] = str(tables)
    try:
        lib = _library()
    except HyphenationError as exc:
        return [set() for _ in source_lines], [str(exc)]

    hyphen_tables = f"{table},{hyphen_table}".encode("utf-8")
    table_list = str(table).encode("utf-8")
    display = tables / "ru-brf.dis"
    if not display.is_file():
        return [set() for _ in source_lines], ["не найдена таблица вывода Брайля"]
    display_bytes = str(display).encode("utf-8")
    results: list[set[int]] = []
    warnings: list[str] = []

    for source, translated in zip(source_lines, translated_lines):
        # То же преобразование, что и в braille.translate_lines: иначе
        # направленные кавычки или опознавательные точки скобок сдвинут
        # соответствие клеток и переносов.
        source = prepare_source_text(source)
        confirmed_digits = confirmed_phone_numbers(source)
        n = len(source)
        if n == 0:
            results.append(set())
            continue
        input_hyphens = bytearray(b"0" * n)

        for match in _WORD_RE.finditer(source):
            word = match.group(0)
            if len(word) < 4:
                continue
            word_buf = (ctypes.c_uint32 * len(word))(*map(ord, word))
            hyphen_buf = ctypes.create_string_buffer(len(word) + 1)
            ok = lib.lou_hyphenate(
                hyphen_tables, word_buf, len(word), hyphen_buf, 0
            )
            if not ok:
                continue
            for i, value in enumerate(hyphen_buf.raw[: len(word)]):
                if i and value == ord("1"):
                    input_hyphens[match.start() + i] = ord("1")

        size = max(64, len(source) * 8 + 64)
        inbuf = (ctypes.c_uint32 * n)(*map(ord, source))
        outbuf = (ctypes.c_uint32 * size)()
        inlen = ctypes.c_int(n)
        outlen = ctypes.c_int(size)
        input_pos = (ctypes.c_int * size)()
        input_buf = ctypes.create_string_buffer(bytes(input_hyphens) + b"\0", n + 1)
        output_hyphens = ctypes.create_string_buffer(size)
        ok = lib.lou_translatePrehyphenated(
            table_list,
            inbuf,
            ctypes.byref(inlen),
            outbuf,
            ctypes.byref(outlen),
            None,
            None,
            None,
            input_pos,
            None,
            input_buf,
            output_hyphens,
            0,
        )
        ascii_buf = (ctypes.c_uint32 * size)()
        shown = (
            lib.lou_dotsToChar(display_bytes, outbuf, ascii_buf, outlen.value, 0)
            if ok
            else 0
        )
        raw = "".join(chr(value) for value in ascii_buf[: outlen.value]) if shown else ""
        fixed, removed = phone_number_sign_fix(raw, confirmed_digits=confirmed_digits)
        if not ok or not shown or fixed != translated:
            results.append(set())
            warnings.append(
                "не удалось сопоставить переносы со строками Брайля; слово разбито без переноса"
            )
            continue
        raw_marks = {
            i
            for i, value in enumerate(output_hyphens.raw[: outlen.value])
            if value == ord("1")
        }
        dropped = set(removed)
        marks = {
            i - bisect_left(removed, i)
            for i in raw_marks
            if i not in dropped
        }
        results.append(marks)

    return results, warnings
