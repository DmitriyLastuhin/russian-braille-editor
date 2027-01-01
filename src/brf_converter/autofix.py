"""Автоматическая проверка и безопасное исправление текста.

Механические замечания (лишние пробелы, повтор слова и т. п.) исправляются
однозначно.  Орфографическую замену применяем только тогда, когда Hunspell
предложил один явно лучший вариант; спорные слова остаются человеку.

Набор механических правил ориентирован на операции форматирования
программы «Балаболка» (Илья Морозов, cross-plus-a.com): пробелы вокруг
скобок и знаков препинания, разрядка букв, исправление ошибок распознавания
для кириллицы.  Исходный код «Балаболки» не используется.
"""

from __future__ import annotations

import re
import threading
import time
from dataclasses import dataclass, field

from .emphasis import remap_spans
from .models import Block
from .proofread import Issue, check_blocks, check_spelling
from .spellcheck import (
    RUSSIAN_WORD_RE,
    RussianSpellchecker,
    is_frequent_russian_word,
)


@dataclass(slots=True)
class AutoFixReport:
    """Что изменила автоматическая проверка и что ещё осталось."""

    mechanical_fixes: int = 0
    spelling_fixes: int = 0
    changed_blocks: int = 0
    replacements: list[tuple[str, str]] = field(default_factory=list)
    remaining: list[Issue] = field(default_factory=list)
    remaining_spelling: int = 0
    cancelled: bool = False
    suggestion_limit_reached: bool = False
    excluded_skipped: int = 0
    spelling_autofix_skipped: bool = False
    spelling_unknown_words: int = 0
    removed_empty_blocks: int = 0

    @property
    def remaining_total(self) -> int:
        return len(self.remaining)

    @property
    def total_fixes(self) -> int:
        return self.mechanical_fixes + self.spelling_fixes


_REPEATED_WORD_RE = re.compile(
    r"\b([А-Яа-яЁёA-Za-z]+)[ \t]+\1\b", re.IGNORECASE
)
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
_SPACE_RUN_RE = re.compile(r"\s+")
_ZERO_WIDTH_RE = re.compile(r"[\u200b-\u200f\u2060-\u2064\ufeff]")
_SPACE_BEFORE_PUNCT_RE = re.compile(r"[ \t]+(?=[,.;:!?…])")
_MISSING_SPACE_RE = re.compile(
    r"(?<=[А-Яа-яЁёA-Za-z0-9])[,;:!?](?=[А-Яа-яЁёA-Za-z0-9])"
)
_SPACE_AFTER_OPEN_RE = re.compile(r"([(\[{«„])[ \t]+")
_SPACE_BEFORE_CLOSE_RE = re.compile(r"[ \t]+([)\]}»”])")
_MISSING_SPACE_BEFORE_OPEN_RE = re.compile(r"(?<=[А-Яа-яЁё])([(\[{«])")
_MISSING_SPACE_AFTER_CLOSE_RE = re.compile(r"([)\]}»”])(?=[А-Яа-яЁё])")
_STRAIGHT_QUOTES_RE = re.compile(r'(?<![\w])"([^"\n]+)"(?![\w])')
_MIXED_WORD_RE = re.compile(r"[A-Za-zА-Яа-яЁё]+")
_SPACED_WORD_RE = re.compile(
    r"(?<![А-Яа-яЁёA-Za-z])(?:[А-Яа-яЁё][ \t]+){2,}[А-Яа-яЁё](?![А-Яа-яЁёA-Za-z])"
)
_LATIN_TO_CYRILLIC = str.maketrans(
    "ABCEHKMOPTXYaceopxy", "АВСЕНКМОРТХУасеорху"
)
_CYRILLIC_TO_LATIN = str.maketrans(
    "АВСЕНКМОРТХУасеорху", "ABCEHKMOPTXYaceopxy"
)
_DIGIT_LOWER_RE = re.compile(r"(?<=\d)(?=[а-яё])")
_LOWER_WORD_RE = re.compile(r"[а-яё]+")
_DOUBLE_LOW_PUNCT_RE = re.compile(r"([,;:])\1+")
_EM_DASH_BEFORE_RE = re.compile(r"(?<=\S)—")
_EM_DASH_AFTER_RE = re.compile(r"—(?=\S)")


def _has_visible_content(text: str) -> bool:
    """Остаётся ли в абзаце что-то кроме пробелов, мусора и невидимых знаков."""

    text = _CONTROL_RE.sub("", text).replace("\ufffd", "")
    text = _ZERO_WIDTH_RE.sub("", text)
    return bool(text.strip())


def fix_mechanical(text: str) -> tuple[str, int]:
    """Исправить однозначные механические замечания одной строки."""

    count = 0
    line_ending = "\n" if text.endswith("\n") else ""
    if line_ending:
        text = text[:-1]
    text, n = _CONTROL_RE.subn("", text)
    count += n
    removed = text.count("\ufffd")
    text = text.replace("\ufffd", "")
    count += removed
    text, n = _ZERO_WIDTH_RE.subn("", text)
    count += n
    # Повтор может идти цепочкой («очень очень очень»), поэтому повторяем,
    # пока соседние одинаковые слова не исчезнут.
    while True:
        text, n = _REPEATED_WORD_RE.subn(lambda match: match.group(1), text)
        if not n:
            break
        count += n
    # Внутри одного абзаца табуляция, неразрывные и прочие пробельные
    # символы не несут смысла. Все серии пробелов заменяем одним обычным.
    count += sum(
        1 for match in _SPACE_RUN_RE.finditer(text) if match.group(0) != " "
    )
    text = _SPACE_RUN_RE.sub(" ", text)
    stripped = text.strip()
    if stripped != text:
        text = stripped
        if not line_ending:
            count += 1
    text, n = _SPACE_BEFORE_PUNCT_RE.subn("", text)
    count += n
    text, n = _DOUBLE_LOW_PUNCT_RE.subn(r"\1", text)
    count += n
    text, n = _EM_DASH_BEFORE_RE.subn(" —", text)
    count += n
    text, n = _EM_DASH_AFTER_RE.subn("— ", text)
    count += n

    def straight_quotes(text: str) -> tuple[str, int]:
        if text.count('"') % 2:
            return text, 0
        if not any("А" <= char <= "я" or char in "Ёё" for char in text):
            return text, 0
        return _STRAIGHT_QUOTES_RE.subn("«\\1»", text)

    def bracket_spaces(text: str) -> tuple[str, int]:
        total = 0
        for pattern, replacement in (
            (_SPACE_AFTER_OPEN_RE, r"\1"),
            (_SPACE_BEFORE_CLOSE_RE, r"\1"),
            (_MISSING_SPACE_BEFORE_OPEN_RE, r" \1"),
            (_MISSING_SPACE_AFTER_CLOSE_RE, r"\1 "),
        ):
            text, n = pattern.subn(replacement, text)
            total += n
        return text, total

    text, n = straight_quotes(text)
    count += n
    text, n = bracket_spaces(text)
    count += n

    parts: list[str] = []
    position = 0
    added = 0
    for match in _MISSING_SPACE_RE.finditer(text):
        before = text[match.start() - 1]
        after = text[match.end()]
        if before.isdigit() and after.isdigit():
            continue
        parts.append(text[position:match.end()])
        parts.append(" ")
        position = match.end()
        added += 1
    if added:
        parts.append(text[position:])
        text = "".join(parts)
    if line_ending and not text.endswith("\n"):
        text += line_ending
    return text, count + added


def fix_dictionary_mechanics(
    text: str, checker: RussianSpellchecker
) -> tuple[str, int]:
    """Исправить разрядку букв и смешение алфавитов, если словарь подтверждает."""

    count = 0

    def spaced(match: re.Match[str]) -> str:
        nonlocal count
        whole = match.group(0)
        joined = re.sub(r"\s+", "", whole)
        if len(joined) >= 4 and checker.is_correct(joined):
            count += 1
            return joined
        return whole

    text = _SPACED_WORD_RE.sub(spaced, text)

    def mixed(match: re.Match[str]) -> str:
        nonlocal count
        word = match.group(0)
        has_cyrillic = any("А" <= ch <= "я" or ch in "Ёё" for ch in word)
        has_latin = any("A" <= ch <= "Z" or "a" <= ch <= "z" for ch in word)
        if not (has_cyrillic and has_latin):
            return word
        cyrillic = word.translate(_LATIN_TO_CYRILLIC)
        latin = word.translate(_CYRILLIC_TO_LATIN)
        cyrillic_ok = (
            cyrillic != word
            and not any("A" <= ch <= "Z" or "a" <= ch <= "z" for ch in cyrillic)
            and checker.is_correct(cyrillic)
        )
        latin_ok = (
            latin != word
            and not any("А" <= ch <= "я" or ch in "Ёё" for ch in latin)
            and checker.is_correct(latin)
        )
        if cyrillic_ok and not latin_ok:
            count += 1
            return cyrillic
        if latin_ok and not cyrillic_ok:
            count += 1
            return latin
        return word

    text = _MIXED_WORD_RE.sub(mixed, text)
    return text, count


def _edit_distance(first: str, second: str) -> int:
    """Расстояние Дамерау — Левенштейна (перестановки соседних букв)."""

    rows, cols = len(first), len(second)
    if not rows:
        return cols
    if not cols:
        return rows
    table = [[0] * (cols + 1) for _ in range(rows + 1)]
    for i in range(rows + 1):
        table[i][0] = i
    for j in range(cols + 1):
        table[0][j] = j
    for i in range(1, rows + 1):
        for j in range(1, cols + 1):
            cost = 0 if first[i - 1] == second[j - 1] else 1
            table[i][j] = min(
                table[i - 1][j] + 1,
                table[i][j - 1] + 1,
                table[i - 1][j - 1] + cost,
            )
            if (
                i > 1
                and j > 1
                and first[i - 1] == second[j - 2]
                and first[i - 2] == second[j - 1]
            ):
                table[i][j] = min(table[i][j], table[i - 2][j - 2] + 1)
    return table[rows][cols]


def choose_autocorrection(word: str, checker: RussianSpellchecker) -> str | None:
    """Вернуть только уверенно лучшую замену опечатки или None.

    Автозамена — только консервативная: слово и замена должны совпадать по
    первой и последней букве, кандидат должен быть частым русским словом из
    FrequencyWords, а всё слово — обычным строчным или с заглавной первой
    буквой.  Не трогаем CamelCase, растянутые повторы букв, короткие слова и
    слова из одних прописных.  Сравниваем без учёта регистра, но замену берём
    в написании Hunspell.  Среди подсказок предпочитаем ближайшую по
    написанию; одинаково хорошие варианты считаем неоднозначными.
    """

    if len(word) < 4 or not word.isalpha() or not (word.islower() or word.istitle()):
        return None
    if re.search(r"(.)\1\1", word.casefold()):
        return None
    lowered = word.lower()
    first_letter = lowered[0]
    last_letter = lowered[-1]
    scored: list[tuple[float, str]] = []
    for candidate in checker.suggest(word, limit=20):
        if (
            not candidate
            or candidate == word
            or not (candidate.islower() or candidate.istitle())
            or any(char.isspace() for char in candidate)
            or not candidate.replace("-", "").isalpha()
        ):
            continue
        lowered_candidate = candidate.lower()
        if (
            lowered_candidate[0] != first_letter
            or lowered_candidate[-1] != last_letter
            or not is_frequent_russian_word(candidate)
        ):
            continue
        if len(candidate) < len(word):
            # A shorter correction is allowed only when it removes one of two
            # identical adjacent letters: «школаа» → «школа».  Other deletions
            # («ресно» → «рено») are too often a wrong guess.
            if len(candidate) != len(word) - 1:
                continue
            removed_double = any(
                lowered[i] == lowered[i - 1]
                and lowered[:i] + lowered[i + 1:] == lowered_candidate
                for i in range(1, len(lowered))
            )
            if not removed_double:
                continue
        distance = _edit_distance(lowered, lowered_candidate)
        score = distance
        if len(candidate) != len(word):
            score += 0.25
        if lowered_candidate[-1] != lowered[-1]:
            score += 0.5
        scored.append((score, candidate))
    if not scored:
        return None
    scored.sort()
    best_score, best = scored[0]
    if best_score > 1.5:
        return None
    if len(scored) > 1 and abs(scored[1][0] - best_score) < 1e-9:
        return None
    return best


def _replace_words(text: str, replacements: dict[str, str]) -> tuple[str, int]:
    count = 0

    def substitute(match: re.Match[str]) -> str:
        nonlocal count
        word = match.group(0)
        replacement = replacements.get(word)
        if replacement is None:
            return word
        count += 1
        return replacement

    return RUSSIAN_WORD_RE.sub(substitute, text), count


def _changed_block(block: Block, new_text: str) -> Block:
    """Создать изменённый блок, перенеся на новый текст пометки оформления."""

    return Block(
        kind=block.kind,
        text=new_text,
        level=block.level,
        emphasis=remap_spans(block.text, new_text, block.emphasis),
    )


def merge_broken_words(
    blocks: list[Block],
    checker: RussianSpellchecker,
    *,
    cancel_event: threading.Event | None = None,
) -> tuple[list[Block], int]:
    """Склеить два соседних слова, разорванных при распознавании.

    Склеиваем, только если оба куска словарь не знает, а их объединение
    является словарным словом.  Это отсекает обычные пары известных слов
    («в месте» → «вместе» не трогаем).
    """

    result: list[Block] = []
    total = 0
    for block in blocks:
        if cancel_event is not None and cancel_event.is_set():
            result.append(block)
            continue
        text = block.text
        merged_total = 0
        for _ in range(3):
            matches = list(RUSSIAN_WORD_RE.finditer(text))
            if len(matches) < 2:
                break
            parts: list[str] = []
            position = 0
            index = 0
            merged = 0
            while index < len(matches) - 1:
                left = matches[index]
                right = matches[index + 1]
                gap = text[left.end():right.start()]
                if gap in (" ", "\t"):
                    left_word = left.group(0)
                    right_word = right.group(0)
                    if (
                        not checker.is_correct(left_word)
                        and not checker.is_correct(right_word)
                        and checker.is_correct(left_word + right_word)
                    ):
                        parts.append(text[position:left.start()])
                        parts.append(left_word + right_word)
                        position = right.end()
                        merged += 1
                        index += 2
                        continue
                index += 1
            if not merged:
                break
            text = "".join(parts) + text[position:]
            merged_total += merged
            if cancel_event is not None and cancel_event.is_set():
                break
        if merged_total:
            result.append(_changed_block(block, text))
            total += merged_total
        else:
            result.append(block)
    return result, total


def fix_digit_letter_spaces(
    blocks: list[Block],
    checker: RussianSpellchecker,
    *,
    cancel_event: threading.Event | None = None,
) -> tuple[list[Block], int]:
    """Вставить пробел между числом и русским словом: «28октября»."""

    result: list[Block] = []
    total = 0
    for block in blocks:
        if cancel_event is not None and cancel_event.is_set():
            result.append(block)
            continue
        text = block.text
        parts: list[str] = []
        position = 0
        changed = 0
        for match in _DIGIT_LOWER_RE.finditer(text):
            word_match = _LOWER_WORD_RE.match(text, match.start())
            if word_match is None or len(word_match.group(0)) < 2:
                continue
            suffix = word_match.group(0)
            if not checker.is_correct(suffix):
                continue
            parts.append(text[position:match.start()])
            parts.append(" ")
            position = match.start()
            changed += 1
        if changed:
            parts.append(text[position:])
            result.append(_changed_block(block, "".join(parts)))
            total += changed
        else:
            result.append(block)
    return result, total


def auto_fix_blocks(
    blocks: list[Block],
    checker: RussianSpellchecker,
    *,
    cancel_event: threading.Event | None = None,
    excluded_words: set[str] | list[str] | tuple[str, ...] | None = None,
    suggestion_budget_seconds: float | None = 30.0,
    max_spelling_autofix_words: int = 200,
) -> tuple[list[Block], AutoFixReport]:
    """Автоматически исправить безопасные замечания и заново проверить текст.

    Возвращает изменённые блоки и отчёт.  Пометки курсива и жирного
    переносятся на изменённый текст.  На подбор орфографических подсказок
    даётся ограниченное время; если лимит достигнут, оставшиеся замечания
    сохраняются, а повторный запуск продолжит работу.
    """

    report = AutoFixReport()
    working: list[Block] = []
    originals: list[str] = []
    for block in blocks:
        if not _has_visible_content(block.text):
            report.removed_empty_blocks += 1
            report.mechanical_fixes += 1
            continue
        # Копия нужна, чтобы не изменять входные блоки вызывающего кода.
        working.append(
            Block(
                kind=block.kind,
                text=block.text,
                level=block.level,
                emphasis=list(block.emphasis),
            )
        )
        originals.append(block.text)
    excluded = {str(word).casefold() for word in (excluded_words or ()) if word}

    def cancelled() -> bool:
        return cancel_event is not None and cancel_event.is_set()

    # Чистые механические правила и правила, подтверждаемые словарём.
    for index, block in enumerate(working):
        if cancelled():
            report.cancelled = True
            return working, report
        new_text, fixed = fix_mechanical(block.text)
        if new_text != block.text:
            working[index] = _changed_block(block, new_text)
            report.mechanical_fixes += fixed
            block = working[index]

        new_text, fixed = fix_dictionary_mechanics(block.text, checker)
        if new_text != block.text:
            working[index] = _changed_block(block, new_text)
            report.mechanical_fixes += fixed

    if cancelled():
        report.cancelled = True
        return working, report
    issues = check_spelling(working, checker, cancel_event=cancel_event)
    if cancelled():
        report.cancelled = True
        return working, report

    # Ошибки распознавания: разорванные слова и слитые число+слово.
    working, merged = merge_broken_words(working, checker, cancel_event=cancel_event)
    report.mechanical_fixes += merged
    working, digit_fixed = fix_digit_letter_spaces(
        working, checker, cancel_event=cancel_event
    )
    report.mechanical_fixes += digit_fixed
    if cancelled():
        report.cancelled = True
        return working, report

    present_words: set[str] = set()
    for block in working:
        present_words.update(
            match.group(0) for match in RUSSIAN_WORD_RE.finditer(block.text)
        )

    replacements: dict[str, str] = {}
    unknown_words = [
        word
        for word in {issue.word for issue in issues if issue.word}
        if word in present_words
    ]
    report.spelling_unknown_words = len(unknown_words)
    if len(unknown_words) > max_spelling_autofix_words:
        report.spelling_autofix_skipped = True
    else:
        deadline = (
            time.monotonic() + max(0.0, float(suggestion_budget_seconds))
            if suggestion_budget_seconds is not None
            else None
        )
        for word in sorted(unknown_words):
            if word.casefold() in excluded:
                report.excluded_skipped += 1
                continue
            if deadline is not None and time.monotonic() >= deadline:
                report.suggestion_limit_reached = True
                break
            choice = choose_autocorrection(word, checker)
            if choice is not None:
                replacements[word] = choice

    if replacements:
        for index, block in enumerate(working):
            new_text, fixed = _replace_words(block.text, replacements)
            if fixed:
                working[index] = _changed_block(block, new_text)
                report.spelling_fixes += fixed
        report.replacements = sorted(replacements.items())

    if cancelled():
        report.cancelled = True
        return working, report

    report.changed_blocks = sum(
        1 for old, block in zip(originals, working) if old != block.text
    ) + report.removed_empty_blocks
    technical = check_blocks(working, cancel_event=cancel_event)
    spelling = check_spelling(working, checker, cancel_event=cancel_event)
    if cancelled():
        report.cancelled = True
        return working, report
    report.remaining = sorted(
        technical + spelling,
        key=lambda issue: (
            issue.block_index,
            issue.start if issue.start is not None else -1,
            issue.message,
        ),
    )
    report.remaining_spelling = len(spelling)
    return working, report
