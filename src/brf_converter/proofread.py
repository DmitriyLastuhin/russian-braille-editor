from __future__ import annotations

import re
import threading
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass

from .models import Block
from .spellcheck import RUSSIAN_WORD_RE, RussianSpellchecker


@dataclass(frozen=True, slots=True)
class Issue:
    """One possible problem in an editable text block."""

    block_index: int
    message: str
    start: int | None = None
    end: int | None = None
    word: str | None = None


_REPEATED_WORD_RE = re.compile(
    r"\b([А-Яа-яЁёA-Za-z]{2,})[ \t]+\1\b", re.IGNORECASE
)
_WORD_RE = re.compile(r"[A-Za-zА-Яа-яЁё]+")
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
_SPACE_BEFORE_PUNCT_RE = re.compile(r"[ \t]+(?=[,.;:!?…])")
_MISSING_SPACE_RE = re.compile(r"(?<=[А-Яа-яЁёA-Za-z0-9])[,;:!?](?=[А-Яа-яЁёA-Za-z0-9])")
_SPACE_AFTER_OPEN_RE = re.compile(r"([(\[{«„])[ \t]+")
_SPACE_BEFORE_CLOSE_RE = re.compile(r"[ \t]+([)\]}»])")
_MISSING_SPACE_BEFORE_OPEN_RE = re.compile(r"(?<=[А-Яа-яЁё])([(\[{«])")
_MISSING_SPACE_AFTER_CLOSE_RE = re.compile(r"([)\]}»])(?=[А-Яа-яЁё])")
_STRAIGHT_QUOTES_RE = re.compile(r'(?<![\w])"([^"\n]+)"(?![\w])')

_BRACKET_PAIRS = {"(": ")", "[": "]", "{": "}"}
_QUOTE_PAIRS = (("«", "»"), ("„", "“"), ("“", "”"))
_COMMON_PUNCTUATION = set(
    " .,;:!?…-–—()[]{}«»„“”\"'№§%+*/\\=<>@#&_^~`|•●▪◦‣·"
)


def _add(
    issues: list[Issue],
    index: int,
    message: str,
    start: int | None = None,
    end: int | None = None,
    word: str | None = None,
) -> None:
    issues.append(Issue(index, message, start, end, word))


def check_blocks(
    blocks: list[Block],
    *,
    progress: Callable[[int, int], None] | None = None,
    cancel_event: threading.Event | None = None,
) -> list[Issue]:
    """Find likely typos and leftovers that can be checked without a dictionary.

    These are hints, not automatic corrections: the editor always shows them
    to the user and never changes the text by itself.
    """

    issues: list[Issue] = []
    for index, block in enumerate(blocks):
        if cancel_event is not None and cancel_event.is_set():
            break
        if progress is not None and index % 100 == 0:
            progress(index, len(blocks))
        text = block.text
        if not text:
            _add(issues, index, "пустой абзац")
            continue

        for match in re.finditer(r" {2,}", text):
            _add(issues, index, "двойной пробел", match.start(), match.end())
        for match in _CONTROL_RE.finditer(text):
            _add(issues, index, "невидимый управляющий символ", match.start(), match.end())
        for match in re.finditer("\ufffd", text):
            _add(issues, index, "символ-заменитель U+FFFD", match.start(), match.end())
        for match in _SPACE_BEFORE_PUNCT_RE.finditer(text):
            _add(issues, index, "пробел перед знаком препинания", match.start(), match.end())
        for match in _MISSING_SPACE_RE.finditer(text):
            before = text[match.start() - 1]
            after = text[match.end()]
            if before.isdigit() and after.isdigit():
                continue  # 2,3 and 12:30 are numbers, not missed spaces
            _add(
                issues,
                index,
                "возможно, пропущен пробел после знака препинания",
                match.start(),
                match.end(),
            )
        for match in _SPACE_AFTER_OPEN_RE.finditer(text):
            _add(
                issues, index, "пробел после открывающей скобки или кавычки",
                match.start(), match.end(),
            )
        for match in _SPACE_BEFORE_CLOSE_RE.finditer(text):
            _add(
                issues, index, "пробел перед закрывающей скобкой или кавычкой",
                match.start(), match.end(),
            )
        for match in _MISSING_SPACE_BEFORE_OPEN_RE.finditer(text):
            _add(
                issues, index, "возможно, пропущен пробел перед скобкой или кавычкой",
                match.start(), match.end(),
            )
        for match in _MISSING_SPACE_AFTER_CLOSE_RE.finditer(text):
            _add(
                issues, index, "возможно, пропущен пробел после скобки или кавычки",
                match.start(), match.end(),
            )
        for match in _REPEATED_WORD_RE.finditer(text):
            _add(
                issues,
                index,
                f"повтор слова: «{match.group(1)}»",
                match.start(),
                match.end(),
            )
        for match in _WORD_RE.finditer(text):
            word = match.group(0)
            has_cyrillic = any("А" <= ch <= "я" or ch in "Ёё" for ch in word)
            has_latin = any("A" <= ch <= "Z" or "a" <= ch <= "z" for ch in word)
            if has_cyrillic and has_latin:
                _add(
                    issues,
                    index,
                    f"в слове смешаны русские и латинские буквы: «{word}»",
                    match.start(),
                    match.end(),
                )

        for left, right in _BRACKET_PAIRS.items():
            if text.count(left) != text.count(right):
                _add(issues, index, f"непарная скобка: «{left}» и «{right}»")
        for left, right in _QUOTE_PAIRS:
            if text.count(left) != text.count(right):
                _add(issues, index, f"непарные кавычки: «{left}» и «{right}»")
        if text.count('"') % 2:
            _add(issues, index, "непарная прямая кавычка")

        for match in re.finditer(r"\S", text):
            ch = match.group(0)
            if ch.isspace() or ch.isalnum() or ch in _COMMON_PUNCTUATION:
                continue
            if unicodedata.category(ch) == "Mn":
                # Combining accents (stress marks and similar) are legitimate.
                continue
            _add(
                issues,
                index,
                f"необычный символ: «{ch}» (возможна ошибка распознавания)",
                match.start(),
                match.end(),
            )

        for match in re.finditer("•", text):
            if match.start() > 0 and text[: match.start()].strip():
                _add(issues, index, "маркер списка внутри абзаца", match.start(), match.end())

        if any("А" <= char <= "я" or char in "Ёё" for char in text):
            for match in _STRAIGHT_QUOTES_RE.finditer(text):
                _add(
                    issues,
                    index,
                    "прямые двойные кавычки — можно заменить на «ёлочки»",
                    match.start(),
                    match.end(),
                )

    if progress is not None and not (cancel_event is not None and cancel_event.is_set()):
        progress(len(blocks), len(blocks))
    return issues


def check_spelling(
    blocks: list[Block],
    checker: RussianSpellchecker,
    *,
    progress: Callable[[int, int], None] | None = None,
    cancel_event: threading.Event | None = None,
) -> list[Issue]:
    """Report words not known to the Russian orthographic dictionaries."""

    issues: list[Issue] = []
    for index, block in enumerate(blocks):
        if cancel_event is not None and cancel_event.is_set():
            break
        if progress is not None and index % 100 == 0:
            progress(index, len(blocks))
        for match in RUSSIAN_WORD_RE.finditer(block.text):
            word = match.group(0)
            if len(word) < 2 or word.isupper():
                continue
            if not checker.is_correct(word):
                _add(
                    issues,
                    index,
                    f"слово не найдено в словаре: «{word}» — возможна опечатка",
                    match.start(),
                    match.end(),
                    word=word,
                )
    if progress is not None and not (cancel_event is not None and cancel_event.is_set()):
        progress(len(blocks), len(blocks))
    return issues
