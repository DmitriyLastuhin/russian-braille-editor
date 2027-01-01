from __future__ import annotations

import threading

import pytest

from brf_converter.autofix import (
    auto_fix_blocks,
    choose_autocorrection,
    fix_dictionary_mechanics,
    fix_digit_letter_spaces,
    fix_mechanical,
    merge_broken_words,
)
from brf_converter.models import Block
from brf_converter.emphasis import remap_spans
from brf_converter.gui import describe_autofix_changes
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


def test_mechanical_fixes_are_listed_even_when_there_are_no_spelling_replacements(checker):
    blocks = [Block("paragraph", "Привет ( мир ) !"), Block("paragraph", "Без изменений.")]
    fixed, report = auto_fix_blocks(blocks, checker)
    assert report.mechanical_fixes > 0
    assert report.replacements == []
    lines = describe_autofix_changes(blocks, fixed)
    assert lines
    assert all(line.startswith("Абзац 1:") for line in lines)
    assert any("→" in line for line in lines)
    assert not any(line.startswith("Абзац 2:") for line in lines)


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
    # «ашибка» требовала бы замены первой буквы, «ёжык» нет в списке частых
    # слов — такие неоднозначные случаи остаются человеку.
    assert choose_autocorrection("ашибка", checker) is None
    assert choose_autocorrection("ёжык", checker) is None
    assert choose_autocorrection("деревяный", checker) == "деревянный"
    assert choose_autocorrection("програма", checker) == "программа"
    assert choose_autocorrection("школаа", checker) == "школа"
    assert choose_autocorrection("сабака", checker) == "собака"
    # Ambiguous suggestions are left for the human.
    assert choose_autocorrection("малако", checker) is None
    assert choose_autocorrection("константин", checker) == "Константин"
    assert choose_autocorrection("Превет", checker) == "Привет"
    assert choose_autocorrection("Ашибка", checker) is None
    assert choose_autocorrection("ПРЕВЕТ", checker) is None
    assert choose_autocorrection("превет", checker) != "ревет"
    # FrequencyWords protects against guessing slang or OCR fragments.
    for uncertain in (
        "СкайНет", "Эмммм", "активку", "доус", "живались", "зали", "затель",
        "контрал", "мбит", "нуться", "ресно", "торжению", "форматнул",
    ):
        assert choose_autocorrection(uncertain, checker) is None


def test_auto_fix_blocks_fixes_confidence_and_leaves_ambiguous_words(checker):
    source = "Это  превет мир. Ашибка и сабака, програма.\n"
    blocks = [Block("paragraph", source)]
    fixed, report = auto_fix_blocks(blocks, checker)
    assert fixed[0].text == "Это привет мир. Ашибка и собака, программа.\n"
    assert report.mechanical_fixes == 1
    assert report.spelling_fixes == 3
    assert report.changed_blocks == 1
    assert ("превет", "привет") in report.replacements
    assert ("сабака", "собака") in report.replacements
    assert ("програма", "программа") in report.replacements
    assert report.remaining_total > 0
    assert any(issue.word == "Ашибка" for issue in report.remaining)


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


def test_auto_fix_preserves_emphasis_in_changed_and_unchanged_paragraph(checker):
    blocks = [
        Block("paragraph", "Хороший текст.", emphasis=[(0, 5, "italic")]),
        Block("paragraph", "Это  превет мир.", emphasis=[(5, 11, "bold")]),
    ]
    fixed, report = auto_fix_blocks(blocks, checker)
    assert fixed[0].text == "Хороший текст."
    assert fixed[0].emphasis == [(0, 5, "italic")]
    assert fixed[1].text == "Это привет мир."
    assert fixed[1].emphasis == [(4, 10, "bold")]
    assert report.changed_blocks == 1


def test_remap_spans_shifts_and_extends_emphasis_after_edits():
    old = "Очень   длинное слово."
    new = "Очень длинное слово!"
    assert remap_spans(old, new, [(8, 15, "italic")]) == [(6, 13, "italic")]
    assert remap_spans("превет мир", "привет мир", [(0, 6, "bold")]) == [
        (0, 6, "bold")
    ]
    assert remap_spans("слово", "слово ", [(0, 5, "italic")]) == [
        (0, 5, "italic")
    ]


def test_merge_broken_words_joins_only_two_unknown_parts(checker):
    fixed, count = merge_broken_words(
        [Block("paragraph", "выклю чателя. потря сающий.")], checker
    )
    assert fixed[0].text == "выключателя. потрясающий."
    assert count == 2
    # Both words are known, so a legitimate phrase is not joined.
    assert merge_broken_words([Block("paragraph", "в месте")], checker)[0][0].text == "в месте"


def test_fix_digit_letter_spaces_adds_space_only_before_known_word(checker):
    fixed, count = fix_digit_letter_spaces(
        [Block("paragraph", "28октября 2008 года; 1С остаётся.")], checker
    )
    assert fixed[0].text == "28 октября 2008 года; 1С остаётся."
    assert count == 1


def test_auto_fix_respects_excluded_words_and_suggestion_budget(checker):
    blocks = [Block("paragraph", "превет и сабака")]
    fixed, report = auto_fix_blocks(
        blocks, checker, excluded_words={"превет"}, suggestion_budget_seconds=None
    )
    assert fixed[0].text == "превет и собака"
    assert report.excluded_skipped == 1
    timed_fixed, timed_report = auto_fix_blocks(
        blocks, checker, suggestion_budget_seconds=0
    )
    assert timed_fixed[0].text == "превет и сабака"
    assert timed_report.suggestion_limit_reached is True
    assert timed_report.spelling_fixes == 0


def test_auto_fix_does_not_guess_spelling_in_noisy_text(checker):
    fixed, report = auto_fix_blocks(
        [Block("paragraph", "превет и сабака")],
        checker,
        max_spelling_autofix_words=1,
    )
    assert fixed[0].text == "превет и сабака"
    assert report.spelling_autofix_skipped is True
    assert report.spelling_fixes == 0
    assert report.remaining_spelling == 2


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


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (" \tпривет  \n\t мир\u00a0 ", "привет мир"),
        ("слово\u200bмир", "словомир"),
        ("текст « цитата » и “другое ”.", "текст «цитата» и “другое”."),
        ("слово,, слово;; ещё", "слово, слово; ещё"),
        ("слово—слово", "слово — слово"),
        ("слово —слово", "слово — слово"),
        ("слово— слово", "слово — слово"),
        ("—реплика", "— реплика"),
        ("и и это в в доме", "и это в доме"),
        ("очень очень очень важно", "очень важно"),
        ("слово... конец", "слово... конец"),
        ("Числа 2,3 и 4:5 — не ошибка.", "Числа 2,3 и 4:5 — не ошибка."),
    ],
)
def test_fix_mechanical_normalizes_all_spaces_and_safe_typography(source, expected):
    fixed, _ = fix_mechanical(source)
    assert fixed == expected


def test_auto_fix_removes_whitespace_only_and_control_only_blocks(checker):
    blocks = [
        Block("paragraph", " \t\u00a0"),
        Block("paragraph", "\u200b \ufffd\x00"),
        Block("paragraph", "Полезный текст."),
        Block("paragraph", "\n\n"),
    ]
    fixed, report = auto_fix_blocks(blocks, checker)
    assert [block.text for block in fixed] == ["Полезный текст."]
    assert report.removed_empty_blocks == 3
    assert report.mechanical_fixes >= 3
