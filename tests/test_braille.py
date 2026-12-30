from __future__ import annotations

import pytest

from emotion_converter.braille import translate_lines, translate_text
from emotion_converter.layout import render_brf, wrap_brf
from emotion_converter.models import Block, ConversionOptions
from emotion_converter.normalize import normalize_inline
from emotion_converter.validator import validate_brf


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


def test_validator_finds_blank_and_short_lines():
    assert validate_brf("ABC\r\n\r\nDEF\r\n") != []
    assert validate_brf("DECODED\r\n") != [] or validate_brf("X" * 41 + "\r\n") != []
    assert validate_brf("ПРИВЕТ\r\n") != []

