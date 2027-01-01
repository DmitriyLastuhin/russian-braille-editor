from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from brf_converter.models import (
    BRAILLE_BRF,
    ConversionError,
    ConversionOptions,
)
from brf_converter.pipeline import convert_file
from brf_converter.russian_brl import (
    BRAILLE_ASCII,
    RUSSIAN_BRL_SUFFIX,
    decode_russian_brl,
    encode_russian_brl,
    validate_russian_brl,
)
from brf_converter.validator import validate_brf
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


def test_pipeline_defaults_to_russian_brl_only(tmp_path):
    source = tmp_path / "Виктор и Яна.txt"
    source.write_text("Виктор и Яна. V и Y.\r\n", encoding="utf-8-sig")
    result = convert_file(source, tmp_path / "out")

    assert result.ok
    assert result.russian_brl_path == tmp_path / "out" / (
        source.stem + RUSSIAN_BRL_SUFFIX
    )
    assert result.russian_brl_path.is_file()
    assert result.brf_path is None
    assert result.text_path is None
    assert result.emotion_path is None
    assert [p.name for p in (tmp_path / "out").iterdir()] == [
        "Виктор и Яна-braille-ru.brl"
    ]
    encoded = result.russian_brl_path.read_bytes()
    assert validate_russian_brl(encoded, allow_form_feed=True) == []
    # V и Y попали в контрольные однобайтовые клетки, а не пропали.
    assert b"\x16" in encoded
    assert b"\x19" in encoded


def test_standard_brf_is_the_exclusive_alternative(tmp_path):
    source = factory.make_txt(tmp_path / "book.txt")
    result = convert_file(
        source,
        tmp_path / "out",
        options=ConversionOptions(braille_format=BRAILLE_BRF),
    )
    assert result.ok
    assert result.brf_path and result.brf_path.is_file()
    assert result.russian_brl_path is None
    assert result.text_path is None
    assert result.emotion_path is None
    assert [p.name for p in (tmp_path / "out").iterdir()] == ["book-braille.brf"]
    assert validate_brf(result.brf_path.read_text("ascii"), allow_form_feed=True) == []


def test_clean_and_emotion_text_are_optional_and_independent(tmp_path):
    source = factory.make_txt(tmp_path / "book.txt")
    clean_only = convert_file(
        source,
        tmp_path / "clean",
        options=ConversionOptions(output_clean_text=True),
    )
    assert clean_only.russian_brl_path and clean_only.russian_brl_path.is_file()
    assert clean_only.text_path and clean_only.text_path.is_file()
    assert clean_only.emotion_path is None
    assert sorted(p.name for p in (tmp_path / "clean").iterdir()) == [
        "book-braille-ru.brl",
        "book-text.txt",
    ]

    emotion_only = convert_file(
        source,
        tmp_path / "emotion",
        options=ConversionOptions(output_emotion_text=True),
    )
    assert emotion_only.russian_brl_path and emotion_only.russian_brl_path.is_file()
    assert emotion_only.text_path is None
    assert emotion_only.emotion_path and emotion_only.emotion_path.is_file()
    assert sorted(p.name for p in (tmp_path / "emotion").iterdir()) == [
        "book-braille-ru.brl",
        "book-emotion.txt",
    ]


def test_both_text_extras_are_created_when_requested(tmp_path):
    source = factory.make_txt(tmp_path / "book.txt")
    result = convert_file(
        source,
        tmp_path / "out",
        options=ConversionOptions(
            braille_format=BRAILLE_BRF,
            output_clean_text=True,
            output_emotion_text=True,
        ),
    )
    assert result.brf_path and result.brf_path.is_file()
    assert result.russian_brl_path is None
    assert result.text_path and result.text_path.is_file()
    assert result.emotion_path and result.emotion_path.is_file()
    assert sorted(p.name for p in (tmp_path / "out").iterdir()) == [
        "book-braille.brf",
        "book-emotion.txt",
        "book-text.txt",
    ]


def test_names_of_selected_outputs_stay_synchronized(tmp_path):
    source = factory.make_txt(tmp_path / "book.txt")
    options = ConversionOptions(output_clean_text=True)
    first = convert_file(source, tmp_path / "out", options=options)
    second = convert_file(source, tmp_path / "out", options=options)
    assert first.russian_brl_path and first.russian_brl_path.name == "book-braille-ru.brl"
    assert first.text_path and first.text_path.name == "book-text.txt"
    assert second.russian_brl_path
    assert second.russian_brl_path.name == "book-braille-ru (2).brl"
    assert second.text_path and second.text_path.name == "book-text (2).txt"
    assert second.russian_brl_path.parent == first.russian_brl_path.parent
    assert second.russian_brl_path.exists() and second.text_path.exists()


def test_unknown_combined_format_is_rejected(tmp_path):
    source = factory.make_txt(tmp_path / "book.txt")
    with pytest.raises(ConversionError, match="неизвестный основной формат Брайля"):
        convert_file(
            source,
            tmp_path / "out",
            options=ConversionOptions(braille_format="both"),
        )
    assert not (tmp_path / "out").exists()


def test_cli_has_exclusive_format_and_optional_text_outputs(tmp_path, capsys):
    from brf_converter.cli import main

    source = factory.make_txt(tmp_path / "book.txt")
    out = tmp_path / "default"
    code = main([str(source), "-o", str(out)])
    assert code == 0
    assert (out / "book-braille-ru.brl").is_file()
    assert not (out / "book-braille.brf").exists()
    assert not (out / "book-text.txt").exists()
    assert not (out / "book-emotion.txt").exists()
    assert [p.name for p in out.iterdir()] == ["book-braille-ru.brl"]
    assert "book-braille-ru.brl" in capsys.readouterr().out

    # Второй основной формат взаимоисключающий: русский BRL не создаётся.
    out_brf = tmp_path / "brf"
    code = main([str(source), "-o", str(out_brf), "--format", "brf"])
    assert code == 0
    assert [p.name for p in out_brf.iterdir()] == ["book-braille.brf"]
    assert not (out_brf / "book-braille-ru.brl").exists()
    assert "book-braille.brf" in capsys.readouterr().out

    # Дополнительные TXT включаются только явно и не меняют основной формат.
    out_texts = tmp_path / "texts"
    code = main([
        str(source), "-o", str(out_texts), "--format", "brf",
        "--text", "--emotion-text",
    ])
    assert code == 0
    assert sorted(p.name for p in out_texts.iterdir()) == [
        "book-braille.brf",
        "book-emotion.txt",
        "book-text.txt",
    ]
    assert not (out_texts / "book-braille-ru.brl").exists()
    output = capsys.readouterr().out
    assert "book-braille.brf" in output
    assert "book-text.txt" in output
    assert "book-emotion.txt" in output
