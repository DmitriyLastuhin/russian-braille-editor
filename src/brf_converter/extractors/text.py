from __future__ import annotations

import re
from pathlib import Path

from ..models import Block, Extraction
from .common import add_block, normalize_bullet


_SENTENCE_END = tuple(".!?…") + ('."', '!"', '?"', ".»", "!»", "?»", ".)")


def decode_bytes(data: bytes) -> tuple[str, str, list[str]]:
    """Decode plain text bytes, preferring conservative, verifiable choices."""

    warnings: list[str] = []
    if data.startswith(b"\xef\xbb\xbf"):
        return data.decode("utf-8-sig"), "utf-8-sig", warnings
    if data.startswith((b"\xff\xfe\x00\x00", b"\x00\x00\xfe\xff")):
        return data.decode("utf-32"), "utf-32", warnings
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16"), "utf-16", warnings

    # UTF-16 without a BOM is common in files exported on Windows.
    if len(data) >= 4 and data[1:2] == b"\x00" and data[3:4] == b"\x00":
        try:
            return data.decode("utf-16-le"), "utf-16-le", warnings
        except UnicodeDecodeError:
            pass
    if len(data) >= 4 and data[0:1] == b"\x00" and data[2:3] == b"\x00":
        try:
            return data.decode("utf-16-be"), "utf-16-be", warnings
        except UnicodeDecodeError:
            pass

    try:
        return data.decode("utf-8"), "utf-8", warnings
    except UnicodeDecodeError:
        pass

    sample = data[:262144]
    tried: list[str] = []
    try:
        from charset_normalizer import from_bytes

        best = from_bytes(sample).best()
        if best is not None and best.encoding:
            enc = best.encoding.replace("_", "-")
            tried.append(enc)
            try:
                return data.decode(enc), enc, ["кодировка определена автоматически: " + enc]
            except (UnicodeDecodeError, LookupError):
                pass
    except Exception:
        pass

    # Russian legacy files most often use Windows-1251; try it before KOI8-R.
    for enc in ("cp1251", "koi8-r", "cp866", "cp1252"):
        if enc in tried:
            continue
        try:
            decoded = data.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
        warnings.append("кодировка определена как " + enc)
        return decoded, enc, warnings

    return data.decode("utf-8", "replace"), "utf-8 (с ошибками)", [
        "не удалось надёжно определить кодировку; часть символов заменена"
    ]


def read_text_auto(path: Path) -> tuple[str, str, list[str]]:
    data = path.read_bytes()
    text, enc, warnings = decode_bytes(data)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    return text, enc, warnings


def _looks_wrapped(current: str, nxt: str) -> bool:
    """Conservative joining of lines broken only by a text editor's wrap."""

    if not current or not nxt:
        return False
    stripped = nxt.lstrip()
    if stripped.startswith(("— ", "– ", "- ", "• ")):
        return False
    if current.rstrip().endswith("-") and len(current.rstrip()) >= 2 and current.rstrip()[-2].isalpha():
        return stripped[:1].islower()
    if current.rstrip().endswith(_SENTENCE_END) or current.rstrip().endswith(":"):
        return False
    # A new line starting with a capital letter usually begins a new paragraph
    # in a plain-text book.  Lowercase starts are typical for wrapped prose.
    return stripped[:1].islower() or stripped[:1] in "«„\"'("


def _join_lines(lines: list[str]) -> list[str]:
    paragraphs: list[str] = []
    current = ""
    for raw in lines:
        line = raw.strip()
        if not line:
            continue
        if not current:
            current = line
            continue
        if _looks_wrapped(current, line):
            if current.endswith("-") and len(current) >= 2 and current[-2].isalpha():
                current = current[:-1] + line
            else:
                current += " " + line
        else:
            paragraphs.append(current)
            current = line
    if current:
        paragraphs.append(current)
    return paragraphs


def extract_plain_text(path: Path) -> Extraction:
    text, encoding, warnings = read_text_auto(path)
    blocks: list[Block] = []

    lines = text.split("\n")
    has_blank_separators = any(not line.strip() for line in lines)
    chunks: list[list[str]] = []
    buf: list[str] = []
    for line in lines:
        if not line.strip():
            if buf:
                chunks.append(buf)
                buf = []
        else:
            buf.append(line)
    if buf:
        chunks.append(buf)

    if not chunks:
        return Extraction(warnings=warnings + ["файл не содержит текста"])

    if not has_blank_separators and len(chunks) == 1:
        # One non-empty line per paragraph is the most common plain-text layout
        # without blank separators.  Do not optimize it away automatically.
        for raw in chunks[0]:
            line = raw.strip()
            if line:
                add_block(blocks, "paragraph", normalize_bullet(line))
    else:
        for chunk in chunks:
            for paragraph in _join_lines(chunk):
                add_block(blocks, "paragraph", normalize_bullet(paragraph))
    return Extraction(blocks=blocks, warnings=warnings)


def extract_markdown(path: Path) -> Extraction:
    text, encoding, warnings = read_text_auto(path)
    from markdown_it import MarkdownIt

    parser = MarkdownIt("commonmark", {"html": True}).enable("table")
    rendered = parser.render(text)
    from .html import extract_html_string

    extraction = extract_html_string(rendered)
    extraction.warnings = warnings + extraction.warnings
    return extraction
