"""Автоматическая проверка и безопасное исправление текста.

Механические замечания (лишние пробелы, повтор слова и т. п.) исправляются
однозначно.  Орфографическую замену применяем только тогда, когда Hunspell
предложил один явно лучший вариант; спорные слова остаются человеку.
"""

from __future__ import annotations

import re
import threading
from dataclasses import dataclass, field

from .models import Block
from .proofread import Issue, check_blocks, check_spelling
from .spellcheck import RUSSIAN_WORD_RE, RussianSpellchecker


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

    @property
    def remaining_total(self) -> int:
        return len(self.remaining)

    @property
    def total_fixes(self) -> int:
        return self.mechanical_fixes + self.spelling_fixes


_REPEATED_WORD_RE = re.compile(
    r"\b([А-Яа-яЁёA-Za-z]{2,})[ \t]+\1\b", re.IGNORECASE
)
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
_MULTISPACE_RE = re.compile(r" {2,}")
_SPACE_BEFORE_PUNCT_RE = re.compile(r"[ \t]+(?=[,.;:!?…])")
_MISSING_SPACE_RE = re.compile(
    r"(?<=[А-Яа-яЁёA-Za-z0-9])[,;:!?](?=[А-Яа-яЁёA-Za-z0-9])"
)


def fix_mechanical(text: str) -> tuple[str, int]:
    """Исправить однозначные механические замечания одной строки."""

    count = 0
    text, n = _CONTROL_RE.subn("", text)
    count += n
    removed = text.count("\ufffd")
    text = text.replace("\ufffd", "")
    count += removed
    text, n = _REPEATED_WORD_RE.subn(lambda match: match.group(1), text)
    count += n
    text, n = _MULTISPACE_RE.subn(" ", text)
    count += n
    text, n = _SPACE_BEFORE_PUNCT_RE.subn("", text)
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
    return text, count + added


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

    Слова короче четырёх букв, слова из одних прописных и слова со смешанным
    алфавитом не трогаем.  Допускаем обычные слова и слова с заглавной первой
    буквой.  Сравниваем без учёта регистра, но замену берём в написании
    Hunspell.  Среди подсказок предпочитаем ближайшую по написанию;
    одинаково хорошие варианты считаем неоднозначными.
    """

    if len(word) < 4 or not word.isalpha():
        return None
    if word.isupper():
        return None
    lowered = word.lower()
    scored: list[tuple[float, str]] = []
    for candidate in checker.suggest(word, limit=20):
        if (
            not candidate
            or candidate == word
            or any(char.isspace() for char in candidate)
            or not candidate.replace("-", "").isalpha()
        ):
            continue
        lowered_candidate = candidate.lower()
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


def auto_fix_blocks(
    blocks: list[Block],
    checker: RussianSpellchecker,
    *,
    max_rounds: int = 2,
    cancel_event: threading.Event | None = None,
) -> tuple[list[Block], AutoFixReport]:
    """Автоматически исправить безопасные замечания и заново проверить текст.

    Возвращает изменённые блоки и отчёт.  В изменённых абзацах пометки
    курсива и жирного сбрасываются, как и при ручной правке абзаца.
    """

    working = [
        Block(
            kind=block.kind,
            text=block.text,
            level=block.level,
            emphasis=list(block.emphasis),
        )
        for block in blocks
    ]
    originals = [block.text for block in blocks]
    report = AutoFixReport()

    for _ in range(max_rounds):
        if cancel_event is not None and cancel_event.is_set():
            report.cancelled = True
            return working, report
        changed = False

        for index, block in enumerate(working):
            new_text, fixed = fix_mechanical(block.text)
            if new_text != block.text:
                working[index] = Block(
                    kind=block.kind,
                    text=new_text,
                    level=block.level,
                    emphasis=[],
                )
                report.mechanical_fixes += fixed
                changed = True

        issues = check_spelling(working, checker, cancel_event=cancel_event)
        if cancel_event is not None and cancel_event.is_set():
            report.cancelled = True
            return working, report

        replacements: dict[str, str] = {}
        for issue in issues:
            word = issue.word
            if word is None or word in replacements:
                continue
            choice = choose_autocorrection(word, checker)
            if choice is not None:
                replacements[word] = choice
        if replacements:
            for index, block in enumerate(working):
                new_text, fixed = _replace_words(block.text, replacements)
                if fixed:
                    working[index] = Block(
                        kind=block.kind,
                        text=new_text,
                        level=block.level,
                        emphasis=[],
                    )
                    report.spelling_fixes += fixed
                    changed = True
            report.replacements.extend(sorted(replacements.items()))

        if not changed:
            break

    if cancel_event is not None and cancel_event.is_set():
        report.cancelled = True
        return working, report

    report.changed_blocks = sum(
        1 for old, block in zip(originals, working) if old != block.text
    )
    technical = check_blocks(working, cancel_event=cancel_event)
    spelling = check_spelling(working, checker, cancel_event=cancel_event)
    if cancel_event is not None and cancel_event.is_set():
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
