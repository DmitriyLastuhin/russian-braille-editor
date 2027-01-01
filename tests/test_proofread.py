from __future__ import annotations

import threading

from brf_converter.models import Block
from brf_converter.proofread import check_blocks


def messages_for(text: str, kind: str = "paragraph") -> list[str]:
    return [
        issue.message
        for issue in check_blocks([Block(kind=kind, text=text)])
    ]


def test_tidy_text_has_no_technical_issues():
    assert check_blocks([Block("paragraph", "Обычный текст без замечаний.")]) == []


def test_reports_double_space_repeated_word_and_mixed_alphabet():
    messages = messages_for("Это  очень очень важно, очень очень важно для рaботы.")
    assert "двойной пробел" in messages
    assert "повтор слова: «очень»" in messages
    assert any("смешаны русские и латинские" in message for message in messages)


def test_reports_unpaired_punctuation_and_odd_symbol():
    messages = messages_for("Текст (без закрывающей скобки и «кавычки» ◆.")
    assert any("непарная скобка" in message for message in messages)
    assert any("необычный символ" in message for message in messages)


def test_reports_possible_missing_space_after_punctuation():
    messages = messages_for("Привет,как дела?")
    assert any("пропущен пробел" in message for message in messages)
    assert messages_for("Числа 2,3 и 4:5 — не ошибка.") == []


def test_check_blocks_reports_progress_and_can_be_stopped():
    cancel = threading.Event()
    seen: list[int] = []

    def progress(done: int, total: int) -> None:
        seen.append(done)
        if done >= 100:
            cancel.set()

    blocks = [Block("paragraph", "Обычный абзац.")] * 250
    check_blocks(blocks, progress=progress, cancel_event=cancel)
    assert 100 in seen
    assert len(seen) < len(blocks)


def test_issue_points_to_block_and_character_range():
    issues = check_blocks(
        [Block("paragraph", "Нормально."), Block("paragraph", "Это  два пробела.")]
    )
    double = next(issue for issue in issues if issue.message == "двойной пробел")
    assert double.block_index == 1
    assert double.start == 3
    assert double.end == 5


def test_regular_list_bullet_is_not_an_issue():
    assert check_blocks([Block("list_item", "• Первый пункт.")]) == []


def test_reports_spaces_inside_brackets_and_missing_space_around_them():
    messages = messages_for("Это ( пример ) и слово(скобка)продолжение.")
    assert "пробел после открывающей скобки или кавычки" in messages
    assert "пробел перед закрывающей скобкой или кавычкой" in messages
    assert any("пропущен пробел перед скобкой" in message for message in messages)
    assert any("пропущен пробел после скобки" in message for message in messages)


def test_reports_straight_quotes_in_russian_but_not_inch_marks():
    messages = messages_for('Он сказал "привет".')
    assert any("прямые двойные кавычки" in message for message in messages)
    inches = messages_for('Размер 5" и 6" — дюймы.')
    assert not any("прямые двойные кавычки" in message for message in inches)
