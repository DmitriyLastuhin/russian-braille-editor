from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from brf_converter.models import ConversionError, ConversionOptions
from brf_converter.pipeline import convert_file
from brf_converter.russian_brl import (
    BRAILLE_ASCII,
    RUSSIAN_BRL_SUFFIX,
    decode_russian_brl,
    encode_russian_brl,
    validate_russian_brl,
)
from tests import factory


ROOT = Path(__file__).resolve().parents[1]


def test_all_64_cells_have_exact_cp866_single_byte_mapping():
    encoded = encode_russian_brl(BRAILLE_ASCII)

    assert len(encoded) == 64
    assert encoded.hex() == (
        "20a031a12eaa32ab22e6a8e42face1af21a533e539ae36e03ea4a6a329ade2e7"
        "2cf135282de338163a25edef60e9eba93ce834ee30a737ea5f3fa27e2319ec3d"
    )
    # Единственные две клетки без подходящего печатного символа в CP866.
    assert encoded[39] == 0x16  # латинская V, точки 1-2-3-6
    assert encoded[61] == 0x19  # латинская Y, точки 1-3-4-5-6
    assert decode_russian_brl(encoded) == BRAILLE_ASCII


def test_roundtrip_preserves_every_cell_and_layout_control():
    brf = " A1B'K2L@CIF/MSP\r\nE3H9O6R^DJG>NTQ\f,*5<-U8V.%[$+X!&;:4\\0Z7(_?W]#Y)=".encode(
        "ascii"
    )
    encoded = encode_russian_brl(brf)

    assert len(encoded) == len(brf)  # строки и страницы не становятся шире
    assert encoded.count(b"\r\n") == brf.count(b"\r\n")
    assert encoded.count(b"\f") == brf.count(b"\f")
    assert decode_russian_brl(encoded).encode("ascii") == brf
    assert validate_russian_brl(encoded, width=80, allow_form_feed=True) == []


def test_pilot_matches_hand_built_file_checked_on_emotion():
    brf = (ROOT / "samples" / "brf-pilot-literary.brf").read_bytes()
    encoded = encode_russian_brl(brf)

    assert len(encoded) == len(brf) == 1536
    assert encoded.count(b"\x16") == 3
    assert encoded.count(b"\x19") == 0
    assert hashlib.sha256(encoded).hexdigest() == (
        "287e30f57d8ea0a01891561e926dcc32b5ae23516b0916420d0d227f67fe5182"
    )
    assert decode_russian_brl(encoded).encode("ascii") == brf


def test_invalid_brf_and_non_carrier_bytes_are_rejected():
    with pytest.raises(ValueError, match="недопустимый символ"):
        encode_russian_brl("abc")
    with pytest.raises(ValueError, match="вне ASCII"):
        encode_russian_brl("Ж")
    with pytest.raises(ValueError, match="недопустимый символ"):
        decode_russian_brl(b"\x00")
    assert validate_russian_brl(b"\x00")


def test_pipeline_writes_russian_brl_next_to_brf(tmp_path):
    source = tmp_path / "Виктор и Яна.txt"
    source.write_text("Виктор и Яна. V и Y.\r\n", encoding="utf-8-sig")
    result = convert_file(source, tmp_path / "out")

    assert result.ok
    assert result.russian_brl_path == tmp_path / "out" / (
        source.stem + RUSSIAN_BRL_SUFFIX
    )
    assert result.russian_brl_path.is_file()
    assert result.brf_path.is_file()
    brf = result.brf_path.read_bytes()
    encoded = result.russian_brl_path.read_bytes()
    assert len(encoded) == len(brf)
    assert decode_russian_brl(encoded).encode("ascii") == brf
    assert validate_russian_brl(encoded, allow_form_feed=True) == []
    # V и Y попали в контрольные однобайтовые клетки, а не пропали.
    assert b"\x16" in encoded
    assert b"\x19" in encoded


def test_russian_brl_can_be_disabled_and_names_stay_synchronized(tmp_path):
    source = factory.make_txt(tmp_path / "book.txt")
    disabled = convert_file(
        source,
        tmp_path / "off",
        options=ConversionOptions(output_russian_brl=False),
    )
    assert disabled.russian_brl_path is None
    assert not (tmp_path / "off" / "book-braille-ru.brl").exists()

    first = convert_file(source, tmp_path / "out")
    second = convert_file(source, tmp_path / "out")
    assert first.russian_brl_path and first.russian_brl_path.name == "book-braille-ru.brl"
    assert second.russian_brl_path
    assert second.russian_brl_path.name == "book-braille-ru (2).brl"
    assert second.russian_brl_path.parent == first.russian_brl_path.parent
    assert second.russian_brl_path.exists()


def test_can_emit_only_russian_brl_without_brf(tmp_path):
    source = factory.make_txt(tmp_path / "book.txt")
    result = convert_file(
        source,
        tmp_path / "out",
        options=ConversionOptions(output_brf=False),
    )

    assert result.ok
    assert result.brf_path is None
    assert not (tmp_path / "out" / "book-braille.brf").exists()
    assert result.russian_brl_path and result.russian_brl_path.is_file()
    assert result.text_path and result.text_path.is_file()
    assert result.emotion_path and result.emotion_path.is_file()
    assert validate_russian_brl(
        result.russian_brl_path.read_bytes(), allow_form_feed=True
    ) == []


def test_conversion_requires_at_least_one_braille_output(tmp_path):
    source = factory.make_txt(tmp_path / "book.txt")
    with pytest.raises(ConversionError, match="ни один формат Брайля"):
        convert_file(
            source,
            tmp_path / "out",
            options=ConversionOptions(output_brf=False, output_russian_brl=False),
        )
    assert not (tmp_path / "out" / "book-braille-ru.brl").exists()
    assert not (tmp_path / "out" / "book-braille.brf").exists()


def test_cli_defaults_to_only_russian_brl_and_has_optional_brf(tmp_path, capsys):
    from brf_converter.cli import main

    source = factory.make_txt(tmp_path / "book.txt")
    out = tmp_path / "default"
    code = main([str(source), "-o", str(out)])
    assert code == 0
    assert (out / "book-braille-ru.brl").is_file()
    assert not (out / "book-braille.brf").exists()
    assert "book-braille-ru.brl" in capsys.readouterr().out

    # Нельзя отключить русский BRL, не включив стандартный BRF.
    code = main([str(source), "-o", str(tmp_path / "none"), "--no-russian-brl"])
    assert code == 2
    assert "не выбран ни один формат Брайля" in capsys.readouterr().err
    assert not (tmp_path / "none").exists()

    # Стандартный BRF остаётся доступен отдельно для кода US и других устройств.
    out_brf = tmp_path / "brf"
    code = main([str(source), "-o", str(out_brf), "--no-russian-brl", "--brf"])
    assert code == 0
    assert (out_brf / "book-braille.brf").is_file()
    assert not (out_brf / "book-braille-ru.brl").exists()
    assert "book-braille.brf" in capsys.readouterr().out

    # При необходимости можно попросить оба формата.
    out_both = tmp_path / "both"
    code = main([str(source), "-o", str(out_both), "--brf"])
    assert code == 0
    assert (out_both / "book-braille.brf").is_file()
    assert (out_both / "book-braille-ru.brl").is_file()
    output = capsys.readouterr().out
    assert "book-braille-ru.brl" in output
    assert "стандартный BRF" in output
