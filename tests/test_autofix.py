from __future__ import annotations

import threading

import pytest

from brf_converter.autofix import (
    auto_fix_blocks,
    choose_autocorrection,
    fix_dictionary_mechanics,
    fix_mechanical,
)
from brf_converter.models import Block
from brf_converter.spellcheck import RussianSpellchecker


@pytest.fixture(scope="module")
def checker():
    return RussianSpellchecker()


def test_fix_mechanical_cleans_spaces_word_repeat_and_control_character():
    text = "Это  очень очень важно,очень важно.\x00"
    fixed, count = fix_mechanical(text)
    assert fixed == "Это очень важно, очень важно."
    assert count == 4


def test_fix_mechanical_keeps_numbers_and_decimal_separators():
    assert fix_mechanical("Числа 2,3 и 4:5 — не ошибка.") == (
        "Числа 2,3 и 4:5 — не ошибка.",
        0,
    )


def test_fix_mechanical_cleans_spaces_inside_brackets_and_guillemets():
    fixed, count = fix_mechanical("Это ( пример ) и « слово».")
    assert fixed == "Это (пример) и «слово»."
    assert count == 3


def test_fix_mechanical_adds_missing_spaces_around_brackets():
    fixed, count = fix_mechanical("слово(скобка)продолжение")
    assert fixed == "слово (скобка) продолжение"
    assert count == 2


def test_fix_mechanical_turns_balanced_straight_quotes_into_guillemets():
    fixed, count = fix_mechanical('Он сказал "привет" и ушёл.')
    assert fixed == "Он сказал «привет» и ушёл."
    assert count == 1
    assert fix_mechanical('Размер 5" и 6" — дюймы.')[0] == 'Размер 5" и 6" — дюймы.'


def test_fix_dictionary_mechanics_collapses_spaced_out_word(checker):
    fixed, count = fix_dictionary_mechanics("Слово: п р о б е л.", checker)
    assert fixed == "Слово: пробел."
    assert count == 1
    assert fix_dictionary_mechanics("и я с", checker) == ("и я с", 0)


def test_fix_dictionary_mechanics_repairs_mixed_alphabet_only_when_dictionary_confirms(checker):
    assert fix_dictionary_mechanics("рaботы", checker) == ("работы", 1)
    assert fix_dictionary_mechanics("cлово", checker) == ("слово", 1)
    # This is not a Russian word in either alphabet: leave it alone.
    assert fix_dictionary_mechanics("ффaфф", checker)[0] == "ффaфф"


def test_choose_autocorrection_prefers_confident_variant_only(checker):
    assert choose_autocorrection("превет", checker) == "привет"
    assert choose_autocorrection("ашибка", checker) == "ошибка"
    assert choose_autocorrection("ёжык", checker) == "ёжик"
    assert choose_autocorrection("деревяный", checker) == "деревянный"
    assert choose_autocorrection("програма", checker) == "программа"
    assert choose_autocorrection("школаа", checker) == "школа"
    # Ambiguous suggestions are left for the human.
    assert choose_autocorrection("сабака", checker) is None
    assert choose_autocorrection("малако", checker) is None
    assert choose_autocorrection("константин", checker) == "Константин"
    assert choose_autocorrection("Превет", checker) == "Привет"
    assert choose_autocorrection("Ашибка", checker) == "Ошибка"
    assert choose_autocorrection("ПРЕВЕТ", checker) is None
    assert choose_autocorrection("превет", checker) != "ревет"


def test_auto_fix_blocks_fixes_confidence_and_leaves_ambiguous_words(checker):
    source = "Это  превет мир. Ашибка и сабака, програма.\n"
    blocks = [Block("paragraph", source)]
    fixed, report = auto_fix_blocks(blocks, checker)
    assert fixed[0].text == "Это привет мир. Ошибка и сабака, программа.\n"
    assert report.mechanical_fixes == 1
    assert report.spelling_fixes == 3
    assert report.changed_blocks == 1
    assert ("превет", "привет") in report.replacements
    assert ("Ашибка", "Ошибка") in report.replacements
    assert ("програма", "программа") in report.replacements
    assert report.remaining_total > 0
    assert any(issue.word == "сабака" for issue in report.remaining)


def test_auto_fix_blocks_rechecks_mechanical_issues_after_editing(checker):
    blocks = [
        Block("paragraph", "Обычный текст."),
        Block("paragraph", "Это  очень очень важно,очень важно."),
    ]
    fixed, report = auto_fix_blocks(blocks, checker)
    assert fixed[1].text == "Это очень важно, очень важно."
    assert report.changed_blocks == 1
    assert not any("двойной пробел" in issue.message for issue in report.remaining)
    assert not any("повтор слова" in issue.message for issue in report.remaining)
    assert not any("пропущен пробел" in issue.message for issue in report.remaining)


def test_auto_fix_does_not_touch_emphasis_of_unchanged_paragraph(checker):
    blocks = [
        Block("paragraph", "Хороший текст.", emphasis=[(0, 5, "italic")]),
        Block("paragraph", "превет", emphasis=[(0, 3, "bold")]),
    ]
    fixed, report = auto_fix_blocks(blocks, checker)
    assert fixed[0].text == "Хороший текст."
    assert fixed[0].emphasis == [(0, 5, "italic")]
    assert fixed[1].text == "привет"
    assert fixed[1].emphasis == []
    assert report.changed_blocks == 1


def test_auto_fix_keeps_uppercase_word_and_fixes_title_case_typo(checker):
    blocks = [Block("paragraph", "Превет и ПРЕВЕТ.")]
    fixed, report = auto_fix_blocks(blocks, checker)
    assert fixed[0].text == "Привет и ПРЕВЕТ."
    assert report.spelling_fixes == 1


def test_auto_fix_can_be_stopped_before_it_changes_anything(checker):
    cancel = threading.Event()
    cancel.set()
    blocks = [Block("paragraph", "Это  превет.")]
    fixed, report = auto_fix_blocks(blocks, checker, cancel_event=cancel)
    assert report.cancelled is True
    assert fixed[0].text == "Это  превет."
    assert report.total_fixes == 0
