from __future__ import annotations

import ctypes
import os

from .paths import liblouis_bin, liblouis_tables
from .russian_rules import (
    confirmed_phone_numbers,
    fix_phone_number_signs,
    prepare_source_text,
)


class BrailleEngineError(RuntimeError):
    pass


_CAPITAL_TABLE = {
    "literary": "ru-litbrl.ctb",
    "detailed": "ru-litbrl-detailed.utb",
}


def _library():
    dll = liblouis_bin().with_name("liblouis.dll")
    if not dll.is_file():
        raise BrailleEngineError(f"не найден liblouis: {dll}")
    try:
        lib = ctypes.CDLL(str(dll))
    except OSError as exc:
        raise BrailleEngineError(f"не удалось загрузить liblouis: {exc}") from exc
    if lib.lou_charSize() != 4:
        raise BrailleEngineError("неподдерживаемая разрядность liblouis")
    uint32_p = ctypes.POINTER(ctypes.c_uint32)
    lib.lou_translate.argtypes = [
        ctypes.c_char_p,
        uint32_p,
        ctypes.POINTER(ctypes.c_int),
        uint32_p,
        ctypes.POINTER(ctypes.c_int),
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_int,
    ]
    lib.lou_translate.restype = ctypes.c_int
    lib.lou_dotsToChar.argtypes = [
        ctypes.c_char_p,
        uint32_p,
        uint32_p,
        ctypes.c_int,
        ctypes.c_int,
    ]
    lib.lou_dotsToChar.restype = ctypes.c_int
    return lib


def _translate_one(lib, text: str, table: bytes, display: bytes) -> str:
    """Translate one block directly through the DLL.

    The command-line ``lou_translate`` utility inserts newlines into long
    output, interprets backslashes as escape prefixes and stops after an
    unmapped hollow glyph.  The C API has none of those input-size limits;
    this matters for real books with long merged paragraphs and web links.
    """

    size = len(text)
    if size == 0:
        return ""
    inbuf = (ctypes.c_uint32 * size)(*map(ord, text))
    capacity = max(256, size * 8 + 256)
    while True:
        outbuf = (ctypes.c_uint32 * capacity)()
        inlen = ctypes.c_int(size)
        outlen = ctypes.c_int(capacity)
        ok = lib.lou_translate(
            table,
            inbuf,
            ctypes.byref(inlen),
            outbuf,
            ctypes.byref(outlen),
            None,
            None,
            None,
            None,
            None,
            0,
        )
        if ok:
            break
        if capacity >= max(4096, size * 64 + 4096):
            raise BrailleEngineError(
                "liblouis не смог перевести слишком длинный фрагмент текста"
            )
        capacity *= 2

    ascii_buf = (ctypes.c_uint32 * capacity)()
    ok = lib.lou_dotsToChar(
        display,
        outbuf,
        ascii_buf,
        outlen.value,
        0,
    )
    if not ok:
        raise BrailleEngineError(
            "liblouis выдал брайлевские клетки, которым нет соответствия в BRF"
        )
    result = "".join(chr(value) for value in ascii_buf[: outlen.value])
    if any(ord(ch) > 127 or ch in "\r\n" for ch in result):
        raise BrailleEngineError("переводчик выдал недопустимый результат")
    return result


def translate_lines(
    texts: list[str],
    *,
    capital_mode: str = "literary",
) -> tuple[list[str], list[str]]:
    """Translate text lines to six-dot Braille ASCII (BRF).

    Returns one BRF string per input line and a list of non-fatal messages.
    liblouis preserves input newlines, which lets us translate a whole document
    in one process while keeping logical blocks separate.
    """

    if capital_mode not in _CAPITAL_TABLE:
        raise ValueError(f"unknown capital mode: {capital_mode!r}")
    if not texts:
        return [], []
    if any("\n" in text or "\r" in text for text in texts):
        raise ValueError("translate_lines expects one line per block")

    tables = liblouis_tables()
    table = tables / _CAPITAL_TABLE[capital_mode]
    display = tables / "ru-brf.dis"
    for path in (table, display):
        if not path.is_file():
            raise BrailleEngineError(f"не найдена таблица liblouis: {path}")

    os.environ["LOUIS_TABLEPATH"] = str(tables)
    lib = _library()
    table_bytes = str(table).encode("utf-8")
    display_bytes = str(display).encode("utf-8")
    lines: list[str] = []
    for text in texts:
        try:
            prepared = prepare_source_text(text)
            translated = _translate_one(lib, prepared, table_bytes, display_bytes)
            lines.append(
                fix_phone_number_signs(
                    translated,
                    confirmed_digits=confirmed_phone_numbers(prepared),
                )
            )
        except BrailleEngineError:
            raise
        except Exception as exc:
            raise BrailleEngineError(f"ошибка перевода Брайля: {exc}") from exc
    return lines, []


def translate_text(text: str, *, capital_mode: str = "literary") -> str:
    """Convenience wrapper for tests: translate plain UTF-8 text."""

    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    source = normalized.split("\n")
    if source and source[-1] == "":
        source.pop()
    result, _ = translate_lines(source or [""], capital_mode=capital_mode)
    return "\n".join(result)


def brf_character_set() -> set[str]:
    """Return the ASCII characters that occur in six-dot Braille ASCII."""

    return set(" !\"#$%&'()*+,-./0123456789:;<=>?@ABCDEFGHIJKLMNOPQRSTUVWXYZ[\\]^_`abcdefghijklmnopqrstuvwxyz{|}~")
