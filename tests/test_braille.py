from __future__ import annotations

import pytest

from brf_converter.braille import translate_lines, translate_text
from brf_converter.hyphenation import hyphen_positions
from brf_converter.layout import render_brf, render_emotion_text, wrap_brf
from brf_converter.models import Block, ConversionOptions
from brf_converter.normalize import normalize_inline
from brf_converter.validator import validate_brf, validate_emotion_text


def test_russian_literary_translation_basic():
    lines, messages = translate_lines(["Привет, мир!"])
    assert lines == ["PRIWET1MIR6"]
    assert messages == []


def test_detailed_translation_marks_capitals():
    literary, _ = translate_lines(["Привет, мир!"], capital_mode="literary")
    detailed, _ = translate_lines(["Привет, мир!"], capital_mode="detailed")
    assert literary == ["PRIWET1MIR6"]
    assert detailed == ["^PRIWET1MIR6"]


def test_yo_is_distinct_from_e():
    lines, _ = translate_lines(["е", "ё", "Е", "Ё"])
    assert lines[0] != lines[1]
    assert lines[0] == lines[2]  # literary Russian Braille does not mark case
    assert lines[1] == lines[3]


def test_number_and_punctuation_notation():
    lines, _ = translate_lines(["В 2026 году."])
    assert "#BJBF" in lines[0]
    assert lines[0].startswith("W #BJBF")


def test_translate_lines_handles_very_long_paragraph_as_one_line():
    text = "слово " * 300
    lines, messages = translate_lines([text])
    assert messages == []
    assert len(lines) == 1
    assert len(lines[0]) > 1000
    assert "\r" not in lines[0] and "\n" not in lines[0]


def test_translate_lines_accepts_backslash_as_text():
    lines, messages = translate_lines(["путь C:\\temp\\файл"])
    assert messages == []
    assert len(lines) == 1


def test_diamond_bullet_is_normalized():
    text, _ = normalize_inline("♦убедитесь, что вас поняли")
    assert text == "• убедитесь, что вас поняли"


def test_empty_input():
    assert translate_lines([]) == ([], [])


def test_normalize_keeps_yo_and_removes_invisible():
    text, warnings = normalize_inline("  Ёлка\u00a0 \u200bмир!  ")
    assert text == "Ёлка мир!"
    assert warnings == []


def test_normalize_reports_replacement():
    text, warnings = normalize_inline("до \ufffd после")
    assert "�" not in text
    assert warnings


def test_wrap_never_exceeds_width_or_breaks_words():
    source = " ".join(["слово"] * 40)
    lines = wrap_brf(source, width=40, first_prefix="  ")
    assert lines[0].startswith("  ")
    assert all(len(line) <= 40 for line in lines)
    assert all(line.strip() for line in lines)
    assert " ".join(" ".join(lines).split()) == source


def test_wrap_splits_only_overlong_words():
    word = "а" * 95
    lines = wrap_brf(word, width=40)
    assert len(lines) == 3
    assert "".join(lines) == word
    assert all(1 <= len(line) <= 40 for line in lines)


def test_wrap_uses_hyphenation_points():
    text = "ABCDEFGHIJ"
    lines = wrap_brf(text, width=8, first_prefix="", hyphen_positions={5})
    assert lines == ["ABCDE-", "FGHIJ"]
    assert all(len(line) <= 8 for line in lines)


def test_first_word_fits_full_continuation_width_and_is_not_torn_by_indent():
    word = "А" * 40
    lines = wrap_brf(word, width=40, first_prefix=" ")
    assert lines == [word]

    digit_word = "#" + "A" * 39
    assert wrap_brf(digit_word, width=40, first_prefix=" ") == [digit_word]

    # Даже если слово длиннее строки, после переноса на строку без отступа
    # для деления доступны все 40 ячеек, а не 39.
    marked = wrap_brf("B" * 61, width=40, first_prefix=" ", hyphen_positions={39})
    assert marked == ["B" * 39 + "-", "B" * 22]
    assert all(len(line) <= 40 for line in marked)


def test_liblouis_finds_russian_hyphenation_points():
    source = ["Рентгеноэлектрокардиографический"]
    translated, messages = translate_lines(source)
    marks, hyphen_messages = hyphen_positions(source, translated)
    assert messages == []
    assert hyphen_messages == []
    assert len(marks) == 1
    assert any(0 < position < len(translated[0]) for position in marks[0])
    lines = wrap_brf(translated[0], width=30, hyphen_positions=marks[0])
    assert any(line.endswith("-") for line in lines)
    assert all(len(line) <= 30 for line in lines)


def test_render_brf_has_no_blank_lines():
    blocks = [
        Block("heading", "Заголовок", 1),
        Block("paragraph", "Первый абзац."),
        Block("list_item", "• Пункт."),
        Block("heading", "Подзаголовок", 2),
        Block("paragraph", "Второй абзац."),
    ]
    translated, _ = translate_lines([b.text for b in blocks])
    lines = render_brf(blocks, translated, ConversionOptions())
    assert lines
    assert all(line for line in lines)
    assert all(len(line) <= 40 for line in lines)
    assert "-" * 40 in lines
    content = "\r\n".join(lines) + "\r\n"
    assert validate_brf(content) == []


def test_default_paragraph_indent_is_one_braille_cell():
    blocks = [Block("paragraph", "Первый абзац."), Block("paragraph", "Второй абзац.")]
    translated, _ = translate_lines([b.text for b in blocks])
    lines = render_brf(blocks, translated, ConversionOptions())
    assert lines[0].startswith(" ")
    assert not lines[0].startswith("  ")
    assert lines[1].startswith(" ")
    assert not lines[1].startswith("  ")


def test_emotion_text_is_prepared_for_builtin_translator():
    blocks = [
        Block("heading", "Заголовок", 1),
        Block("paragraph", "Привет, мир! Это первое предложение."),
        Block("list_item", "• первый пункт"),
        Block("list_item", "1. нумерованный пункт"),
        Block("paragraph", "Второй абзац."),
    ]
    text = render_emotion_text(blocks, ConversionOptions())
    assert text == (
        "заголовок\r\n"
        " привет,мир! это первое предложение.\r\n"
        " первый пункт\r\n"
        " 1. нумерованный пункт\r\n"
        " второй абзац.\r\n"
    )
    assert validate_emotion_text(text) == []
    assert not text.startswith("\ufeff")


def test_emotion_text_detailed_mode_keeps_case_and_big_paragraph():
    blocks = [Block("paragraph", "Привет, мир!"), Block("list_item", "• Пункт")]
    text = render_emotion_text(
        blocks,
        ConversionOptions(capital_mode="detailed", paragraph_indent=2),
    )
    assert text == "  Привет,мир!\r\n  Пункт\r\n"


def test_emotion_text_validator_catches_problems():
    assert validate_emotion_text("привет, мир!\n") != []
    assert validate_emotion_text("\ufeffпривет\r\n") != []
    assert validate_emotion_text(" • привет\r\n") != []


def test_emotion_text_keeps_space_after_number_sign_before_a_word():
    blocks = [Block("paragraph", "№ goddamit web server now you’ll die!")]
    text = render_emotion_text(blocks, ConversionOptions())
    assert "№ goddamit" in text
    assert validate_emotion_text(text) == []
    assert validate_emotion_text("№ 15\r\n") != []


def test_emotion_text_removes_embedded_bullets():
    blocks = [Block("paragraph", "начало • середина • конец")]
    text = render_emotion_text(blocks, ConversionOptions())
    assert "•" not in text
    assert "начало середина конец" in text


def test_emotion_text_uses_word_joiner_between_numbers():
    blocks = [
        Block("paragraph", "Числа: 0, 1, 2, 3, 4, 5, 6, 7, 8, 9."),
        Block("paragraph", "Дроби: 2,3, 4,5, 6,7."),
        Block("paragraph", "Дроби: 2,3; 4,5; 6,7."),
        Block("paragraph", "В 2026, конечно, всё верно."),
        Block("paragraph", "Слова: один; два; три."),
        Block("paragraph", "Номер: № 15. Параграф: § 5."),
    ]
    text = render_emotion_text(blocks, ConversionOptions())
    assert text == (
        " числа: 0,\u20601,\u20602,\u20603,\u20604,\u20605,\u20606,\u20607,\u20608,\u20609.\r\n"
        " дроби: 2,3,\u20604,5,\u20606,7.\r\n"
        " дроби: 2,3;\u20604,5;\u20606,7.\r\n"
        " в 2026,конечно,всё верно.\r\n"
        " слова: один;два;три.\r\n"
        " номер: №15. параграф: §5.\r\n"
    )
    assert validate_emotion_text(text) == []


def test_validator_finds_blank_and_short_lines():
    assert validate_brf("ABC\r\n\r\nDEF\r\n") != []
    assert validate_brf("DECODED\r\n") != [] or validate_brf("X" * 41 + "\r\n") != []
    assert validate_brf("ПРИВЕТ\r\n") != []
