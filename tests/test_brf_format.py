from __future__ import annotations

import pytest

from brf_converter.braille import brf_character_set
from brf_converter.braille_ascii import BRAILLE_ASCII, BRAILLE_ASCII_CHARACTERS
from brf_converter.braille_transcode import (
    ENCODING_BRF,
    ENCODING_UNICODE,
    BrailleTranscodeError,
    _describe_position,
    _brf_tables,
    brf_to_cells,
    cells_to_brf,
    convert_cells,
)
from brf_converter.validator import validate_brf
from brf_converter.models import BRAILLE_BRF, ConversionError, ConversionOptions
from brf_converter.pipeline import convert_file


def test_canonical_braille_ascii_table_matches_liblouis_exactly():
    # en-us-brf.dis — штатная таблица Braille ASCII из liblouis 3.40.0.
    _, mask_to_char = _brf_tables()
    assert "".join(mask_to_char[mask] for mask in range(64)) == BRAILLE_ASCII
    assert len(BRAILLE_ASCII_CHARACTERS) == 64
    assert brf_character_set() == set(BRAILLE_ASCII)
    assert not (brf_character_set() & set("abcdefghijklmnopqrstuvwxyz{|}~`"))


def test_every_canonical_brf_character_decodes_to_its_exact_mask_and_back():
    for mask, char in enumerate(BRAILLE_ASCII):
        cells = brf_to_cells(char)
        assert len(cells) == 1
        assert ord(cells) == 0x2800 + mask
        back, warnings = cells_to_brf(cells)
        assert back == char
        assert warnings == []


@pytest.mark.parametrize(
    "invalid",
    ["hello\r\n", "HELLO {|}\r\n", "HELLO `\r\n", "HELLO~\r\n"],
)
def test_validator_rejects_printable_characters_outside_braille_ascii(invalid):
    problems = validate_brf(invalid)
    assert any("вне Braille ASCII" in problem for problem in problems)


def test_validator_still_accepts_canonical_cells_and_layout_controls():
    assert validate_brf("HELLO , WORLD4\r\n", allow_form_feed=True) == []
    assert validate_brf("ABCDEFGHIJKLMNOPQRSTUVWXYZ\r\n0123456789[]=^_ @\r\n") == []


def test_validator_does_not_glue_lines_across_form_feed():
    # По обе стороны разрыва страницы строки короткие; раньше проверка
    # склеивала их и ошибочно сообщала о длинной строке.
    assert validate_brf("A" * 20 + "\f" + "B" * 25 + "\n", allow_form_feed=True) == []
    assert validate_brf("A\fB\n", allow_form_feed=True) == []
    problems = validate_brf("A   \fB\n", allow_form_feed=True)
    assert any("заканчивается пробелами" in problem for problem in problems)


@pytest.mark.parametrize("source", ["\r\n", "\n", "\f", "\r\n\f", "\r\n\r\n"])
def test_whitespace_only_brf_has_no_braille_cells_and_is_rejected(source):
    with pytest.raises(BrailleTranscodeError, match="не содержит брайлевских знаков"):
        convert_cells(source, ENCODING_BRF, ENCODING_UNICODE)


def test_nonempty_brf_with_only_a_real_blank_cell_is_still_convertible():
    assert convert_cells(" ", ENCODING_BRF, ENCODING_UNICODE)[0] == "\u2800"


def test_cli_rejects_indent_not_smaller_than_width_with_clear_error(tmp_path, capsys):
    from brf_converter.cli import main

    source = tmp_path / "book.txt"
    source.write_text("Первый абзац.\n", encoding="utf-8")
    out = tmp_path / "out"
    code = main([
        str(source), "-o", str(out), "--format", "brf",
        "--width", "10", "--indent", "10",
    ])
    assert code == 2
    assert "меньше ширины строки" in capsys.readouterr().err
    assert not out.exists()


def test_pipeline_reports_bad_indent_as_conversion_error_not_internal_crash(tmp_path):
    source = tmp_path / "book.txt"
    source.write_text("Первый абзац.\n", encoding="utf-8")
    options = ConversionOptions(
        braille_format=BRAILLE_BRF, width=10, paragraph_indent=10
    )
    with pytest.raises(ConversionError, match="должен быть меньше ширины строки"):
        convert_file(source, tmp_path / "out", options=options)


def test_transcode_error_position_counts_single_cr_and_form_feed():
    assert _describe_position("A\rB\rЖ", 4) == "строка 3, позиция 1"
    assert _describe_position("A\fB\f©", 4) == "строка 3, позиция 1"
    assert _describe_position("A\r\nB\r\nЖ", 6) == "строка 3, позиция 1"


def test_brf_error_position_after_utf8_bom_counts_original_bytes(tmp_path):
    source = tmp_path / "bom.brf"
    source.write_bytes(b"\xef\xbb\xbfA\x80")
    from brf_converter.braille_transcode import transcode_file

    with pytest.raises(BrailleTranscodeError, match="0x80 в позиции 5"):
        transcode_file(source, tmp_path / "out", source=ENCODING_BRF, target=ENCODING_UNICODE)
