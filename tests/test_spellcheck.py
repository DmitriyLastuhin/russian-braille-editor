from __future__ import annotations

import pytest

from brf_converter.models import Block
from brf_converter.proofread import check_spelling
from brf_converter.spellcheck import RussianSpellchecker


@pytest.fixture(scope="module")
def checker():
    return RussianSpellchecker()


def test_russian_dictionary_accepts_common_and_compound_words(checker):
    assert checker.is_correct("привет")
    assert checker.is_correct("Привет")
    assert checker.is_correct("слепоглухих")
    assert checker.is_correct("кто-то")
    assert checker.is_correct("МЧС")


def test_russian_dictionary_rejects_typos(checker):
    assert not checker.is_correct("памагите")
    assert not checker.is_correct("сонце")
    assert not checker.is_correct("делатца")


def test_spellchecker_offers_russian_suggestion(checker):
    assert "солнце" in checker.suggest("сонце")


def test_spellcheck_reports_word_position_and_word(checker):
    issues = check_spelling(
        [Block("paragraph", "Это сонце и памагите.")],
        checker,
    )
    assert [issue.word for issue in issues] == ["сонце", "памагите"]
    assert issues[0].start == 4
    assert issues[0].end == 9
    assert "не найдено в словаре" in issues[0].message
