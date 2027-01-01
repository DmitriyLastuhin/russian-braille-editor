from __future__ import annotations

from pathlib import Path

import pytest

from brf_converter.braille_transcode import (
    ENCODING_BRF,
    ENCODING_CHTENIE,
    ENCODING_GOST,
    ENCODING_LOGOS,
    ENCODING_UNICODE,
    BrailleTranscodeError,
    brf_to_cells,
    chtenie_to_cells,
    cells_to_brf,
    cells_to_chtenie,
    cells_to_gost,
    cells_to_logos,
    convert_cells,
    expand_inputs,
    gost_to_cells,
    logos_to_cells,
    transcode_file,
    transcode_many,
    unicode_to_cells,
)

ROOT = Path(__file__).resolve().parents[1]
SAMPLES = ROOT / "samples"


def _unicode_sample() -> str:
    return (SAMPLES / "unicode-check" / "03-formatted-book.txt").read_text(encoding="utf-8")


def _brf_sample() -> str:
    return (
        (SAMPLES / "brf-pilot-formatting.brf")
        .read_bytes()
        .decode("ascii")
        .replace("\r\n", "\n")
    )


def test_unicode_book_sample_converts_to_exact_brf_sample():
    source = _unicode_sample()
    result, warnings = convert_cells(source, ENCODING_UNICODE, ENCODING_BRF)
    assert warnings == []
    assert result == _brf_sample()


def test_brf_book_sample_converts_to_unicode_sample():
    source = _brf_sample()
    result, warnings = convert_cells(source, ENCODING_BRF, ENCODING_UNICODE)
    assert warnings == []
    assert result == _unicode_sample()


def test_round_trip_is_stable():
    brf = "HELLO , WORLD !"
    cells = brf_to_cells(brf)
    assert cells.startswith("\u2813")  # H = dots 125
    back, warnings = cells_to_brf(cells)
    assert back == brf and warnings == []


def test_lowercase_brf_letters_are_accepted_as_aliases():
    assert brf_to_cells("hello") == brf_to_cells("HELLO")


def test_ordinary_space_in_unicode_is_a_blank_cell():
    assert unicode_to_cells("\u2801 \u2809") == "\u2801\u2800\u2809"
    converted, _ = cells_to_brf("\u2801\u2800\u2809")
    assert converted == "A C"


def test_eight_dot_cells_are_reduced_to_six_dot_with_warning():
    converted, warnings = cells_to_brf("\u28c1")  # dots 1, 7, 8
    assert converted == "A"
    assert warnings and "1" in warnings[0] and "7" in warnings[0] and "8" in warnings[0]


def test_line_breaks_and_page_breaks_are_preserved():
    text = "A\r\nB\fC"
    converted, _ = convert_cells(text, ENCODING_BRF, ENCODING_UNICODE)
    assert converted == "\u2801\r\n\u2803\f\u2809"


def test_unicode_with_ordinary_text_is_rejected_with_position():
    with pytest.raises(BrailleTranscodeError) as error:
        unicode_to_cells("\u2801\nПривет")
    message = str(error.value)
    assert "строка 2" in message and "Привет"[:1] in message


def test_brf_with_cyrillic_is_rejected():
    with pytest.raises(BrailleTranscodeError) as error:
        brf_to_cells("HELLO\nПривет")
    assert "строка 2" in str(error.value)
    assert "U+041F" in str(error.value)


def test_tab_is_rejected_in_unicode_braille():
    with pytest.raises(BrailleTranscodeError):
        unicode_to_cells("\u2801\t\u2803")


def test_same_source_and_target_is_rejected():
    with pytest.raises(BrailleTranscodeError):
        convert_cells("A", ENCODING_BRF, ENCODING_BRF)


def test_unknown_encoding_is_rejected():
    with pytest.raises(BrailleTranscodeError):
        convert_cells("A", ENCODING_BRF, "eurobraille")


def test_empty_file_is_rejected():
    with pytest.raises(BrailleTranscodeError):
        convert_cells("", ENCODING_UNICODE, ENCODING_BRF)


def test_transcode_file_writes_utf8_unicode_or_ascii_brf(tmp_path):
    source = tmp_path / "book.txt"
    source.write_bytes("\u2801\u2809\n".encode("utf-8"))
    result = transcode_file(source, tmp_path / "out", source=ENCODING_UNICODE, target=ENCODING_BRF)
    assert result.ok and result.output_path.name == "book-braille.brf"
    assert result.output_path.read_bytes() == b"AC\n"

    result2 = transcode_file(result.output_path, tmp_path / "out2", source=ENCODING_BRF, target=ENCODING_UNICODE)
    assert result2.output_path.read_bytes() == "\u2801\u2809\n".encode("utf-8")
    assert not result2.output_path.read_bytes().startswith(b"\xef\xbb\xbf")


def test_second_conversion_gets_unique_name_and_overwrite_reuses_it(tmp_path):
    source = tmp_path / "book.txt"
    source.write_text("\u2801\n", encoding="utf-8")
    first = transcode_file(source, tmp_path, source=ENCODING_UNICODE, target=ENCODING_BRF)
    second = transcode_file(source, tmp_path, source=ENCODING_UNICODE, target=ENCODING_BRF)
    assert first.output_path.name == "book-braille.brf"
    assert second.output_path.name == "book-braille (2).brf"
    third = transcode_file(
        source, tmp_path, source=ENCODING_UNICODE, target=ENCODING_BRF, overwrite=True
    )
    assert third.output_path == first.output_path


def test_utf8_bom_and_utf16_unicode_are_read(tmp_path):
    utf8 = tmp_path / "bom.txt"
    utf8.write_bytes(b"\xef\xbb\xbf" + "\u2801".encode("utf-8"))
    result = transcode_file(utf8, tmp_path, source=ENCODING_UNICODE, target=ENCODING_BRF)
    assert result.output_path.read_bytes() == b"A"

    utf16 = tmp_path / "wide.txt"
    utf16.write_bytes("\u2801".encode("utf-16"))
    result = transcode_file(utf16, tmp_path, source=ENCODING_UNICODE, target=ENCODING_BRF)
    assert result.output_path.read_bytes() == b"A"


def test_brf_must_be_ascii(tmp_path):
    source = tmp_path / "broken.brf"
    source.write_bytes("AБC".encode("cp1251"))
    with pytest.raises(BrailleTranscodeError) as error:
        transcode_file(source, tmp_path, source=ENCODING_BRF, target=ENCODING_UNICODE)
    assert "ASCII" in str(error.value)


def test_many_continues_after_error_and_reports_progress(tmp_path):
    good = tmp_path / "good.txt"
    good.write_text("\u2801\n", encoding="utf-8")
    bad = tmp_path / "bad.txt"
    bad.write_text("обычный текст\n", encoding="utf-8")
    calls = []
    results = transcode_many(
        [good, bad],
        tmp_path / "out",
        source=ENCODING_UNICODE,
        target=ENCODING_BRF,
        progress=lambda i, n, r: calls.append((i, n, r.ok)),
    )
    assert [(i, n) for i, n, _ in calls] == [(1, 2), (2, 2)]
    assert [r.ok for r in results] == [True, False]
    assert results[1].message and "строка 1" in results[1].message
    assert (tmp_path / "out" / "good-braille.brf").is_file()


def test_expand_inputs_takes_top_level_files_of_a_folder(tmp_path):
    (tmp_path / "a.brf").write_bytes(b"A")
    (tmp_path / "b.txt").write_text("\u2801", encoding="utf-8")
    sub = tmp_path / "sub"
    sub.mkdir()
    (sub / "c.brf").write_bytes(b"C")
    assert [p.name for p in expand_inputs([tmp_path])] == ["a.brf", "b.txt"]


def test_cli_braille_source_defaults_to_opposite_target(tmp_path, capsys):
    from brf_converter.cli import main

    source = tmp_path / "book.txt"
    source.write_bytes("\u2801\u2809\n".encode("utf-8"))
    out = tmp_path / "out"
    code = main([str(source), "-o", str(out), "--braille-source", "unicode"])
    assert code == 0
    assert (out / "book-braille.brf").read_bytes() == b"AC\n"
    printed = capsys.readouterr().out
    assert "1 из 1" in printed


def test_cli_braille_mode_reports_failures_and_rejects_same_encoding(tmp_path, capsys):
    from brf_converter.cli import main

    bad = tmp_path / "bad.txt"
    bad.write_text("обычный текст", encoding="utf-8")
    code = main([str(bad), "-o", str(tmp_path / "out"), "--braille-source", "unicode"])
    assert code == 1
    assert "ОШИБКА" in capsys.readouterr().err

    code = main(
        [str(bad), "--braille-source", "brf", "--braille-target", "brf"]
    )
    assert code == 2
    assert "совпадают" in capsys.readouterr().err


def test_gost_letters_punctuation_and_spaces_map_to_expected_cells():
    assert gost_to_cells("привет мир") == _first_unicode_line()
    assert gost_to_cells("а") == "\u2801"  # точка 1
    assert gost_to_cells("А") == "\u2841"  # точки 1 и 7
    assert gost_to_cells("б, в!") == "\u2803\u2802\u2800\u283a\u2816"
    assert gost_to_cells(" ") == "\u2800"


def _first_unicode_line() -> str:
    return (SAMPLES / "unicode-check" / "01-braille-words.txt").read_text(
        encoding="utf-8"
    ).splitlines()[0]


def test_gost_to_brf_probe_words_match_the_unicode_sample():
    source = "привет мир\r\nпроверка связи\r\n"
    result, warnings = convert_cells(source, ENCODING_GOST, ENCODING_BRF)
    assert warnings == []
    assert result == "PRIWET MIR\r\nPROWERKA SW$ZI\r\n"


def test_gost_round_trip_of_full_unicode_book_preserves_all_cells():
    source = _unicode_sample()
    gost, warnings = convert_cells(source, ENCODING_UNICODE, ENCODING_GOST)
    assert warnings == []
    back, warnings2 = convert_cells(gost, ENCODING_GOST, ENCODING_UNICODE)
    assert warnings2 == []
    assert back == source


def test_brf_to_gost_and_back_preserves_the_book():
    source = _brf_sample()
    gost, warnings = convert_cells(source, ENCODING_BRF, ENCODING_GOST)
    assert warnings == []
    back, warnings2 = convert_cells(gost, ENCODING_GOST, ENCODING_BRF)
    assert warnings2 == []
    assert back == source


def test_gost_table_covers_both_cases_and_every_six_dot_cell():
    from brf_converter.gost_table import GOST_TABLE

    pairs = [token.split(":") for token in GOST_TABLE.split()]
    masks = {int(mask, 16) for _, mask in pairs}
    assert len(pairs) == 222
    assert set(range(64)) <= masks
    assert gost_to_cells("абвгдеёжзийклмнопрстуфхцчшщъыьэюя") != gost_to_cells(
        "АБВГДЕЁЖЗИЙКЛМНОПРСТУФХЦЧШЩЪЫЬЭЮЯ"
    )


def test_gost_rejects_characters_outside_its_table():
    with pytest.raises(BrailleTranscodeError) as error:
        gost_to_cells("привет\tмир")
    assert "ГОСТ-кодировке" in str(error.value)
    assert "строка 1" in str(error.value)


def test_transcode_file_gost_to_brf_writes_ascii(tmp_path):
    source = tmp_path / "gost-probe.brf"
    source.write_bytes("привет мир\r\n".encode("cp866"))
    result = transcode_file(source, tmp_path, source=ENCODING_GOST, target=ENCODING_BRF)
    assert result.ok and result.output_path.name == "gost-probe-braille.brf"
    assert result.output_path.read_bytes() == b"PRIWET MIR\r\n"


def test_transcode_file_brf_to_gost_writes_cp866(tmp_path):
    source = tmp_path / "book.brf"
    source.write_bytes(b"PRIWET MIR\r\n")
    result = transcode_file(source, tmp_path, source=ENCODING_BRF, target=ENCODING_GOST)
    assert result.ok and result.output_path.name == "book-gost.txt"
    text = result.output_path.read_bytes().decode("cp866")
    assert text == "привет мир\r\n"


def test_gost_eight_dot_cell_falls_back_to_six_dots_with_warning():
    # Маска 0x41 есть в таблице (заглавная А), а 0xC0 (точки 7+8) — нет.
    result, warnings = cells_to_gost("\u28c0")
    assert result == " " or len(result) == 1
    assert warnings and "7" in warnings[0] and "8" in warnings[0]


def test_cli_gost_default_target_is_brf(tmp_path, capsys):
    from brf_converter.cli import main

    source = tmp_path / "gost-probe.txt"
    source.write_bytes("привет мир\r\n".encode("cp866"))
    out = tmp_path / "out"
    code = main([str(source), "-o", str(out), "--braille-source", "gost"])
    assert code == 0
    assert (out / "gost-probe-braille.brf").read_bytes() == b"PRIWET MIR\r\n"
    assert "1 из 1" in capsys.readouterr().out


def test_logos_letters_match_and_differ_from_gost_on_symbols():
    assert logos_to_cells("привет мир") == _first_unicode_line()
    assert logos_to_cells("$") == chr(0x2800 + 0x30)
    assert gost_to_cells("$") == chr(0x2800 + 0x19)
    masks = [0x30, 0x39, 0x18, 0x2C, 0x3C, 0x08, 0x10, 0x28, 0x20, 0x3B]
    symbols = "$&[\\]^_{}~"
    assert logos_to_cells(symbols) == "".join(chr(0x2800 + m) for m in masks)


def test_logos_table_covers_all_six_dot_cells_and_has_161_pairs():
    from brf_converter.logos_table import LOGOS_TABLE

    pairs = [token.split(":") for token in LOGOS_TABLE.split()]
    masks = {int(mask, 16) for _, mask in pairs}
    assert len(pairs) == 161
    assert set(range(64)) <= masks


def test_logos_round_trip_of_full_unicode_book_preserves_all_cells():
    source = _unicode_sample()
    logos, warnings = convert_cells(source, ENCODING_UNICODE, ENCODING_LOGOS)
    assert warnings == []
    back, warnings2 = convert_cells(logos, ENCODING_LOGOS, ENCODING_UNICODE)
    assert warnings2 == []
    assert back == source


def test_brf_to_logos_and_back_preserves_the_book():
    source = _brf_sample()
    logos, warnings = convert_cells(source, ENCODING_BRF, ENCODING_LOGOS)
    assert warnings == []
    back, warnings2 = convert_cells(logos, ENCODING_LOGOS, ENCODING_BRF)
    assert warnings2 == []
    assert back == source


def test_logos_rejects_character_missing_from_its_table():
    with pytest.raises(BrailleTranscodeError) as error:
        logos_to_cells("привет № мир")
    assert "кодировке Logos" in str(error.value)
    assert "строка 1" in str(error.value)


def test_transcode_file_logos_to_brf_writes_ascii(tmp_path):
    source = tmp_path / "logos-probe.txt"
    source.write_bytes("привет мир\r\n".encode("cp866"))
    result = transcode_file(source, tmp_path, source=ENCODING_LOGOS, target=ENCODING_BRF)
    assert result.ok and result.output_path.name == "logos-probe-braille.brf"
    assert result.output_path.read_bytes() == b"PRIWET MIR\r\n"


def test_transcode_file_brf_to_logos_writes_cp866(tmp_path):
    source = tmp_path / "book.brf"
    source.write_bytes(b"PRIWET MIR\r\n")
    result = transcode_file(source, tmp_path, source=ENCODING_BRF, target=ENCODING_LOGOS)
    assert result.ok and result.output_path.name == "book-logos.txt"
    assert result.output_path.read_bytes().decode("cp866") == "привет мир\r\n"


def test_cli_logos_default_target_is_brf(tmp_path, capsys):
    from brf_converter.cli import main

    source = tmp_path / "logos-probe.txt"
    source.write_bytes("привет мир\r\n".encode("cp866"))
    out = tmp_path / "out"
    code = main([str(source), "-o", str(out), "--braille-source", "logos"])
    assert code == 0
    assert (out / "logos-probe-braille.brf").read_bytes() == b"PRIWET MIR\r\n"
    assert "1 из 1" in capsys.readouterr().out


def test_chtenie_matches_gost_on_letters_and_differs_on_eight_symbols():
    assert chtenie_to_cells("привет мир") == _first_unicode_line()
    chars = "#@^{|}~№"
    masks = [0x3C, 0x01, 0x18, 0x2F, 0x33, 0x3D, 0x08, 0x1D]
    assert chtenie_to_cells(chars) == "".join(chr(0x2800 + m) for m in masks)
    assert chtenie_to_cells("#") != gost_to_cells("#")
    assert chtenie_to_cells("№") != gost_to_cells("№")


def test_chtenie_table_covers_all_six_dot_cells_and_has_222_pairs():
    from brf_converter.chtenie_table import CHTENIE_TABLE

    pairs = [token.split(":") for token in CHTENIE_TABLE.split()]
    masks = {int(mask, 16) for _, mask in pairs}
    assert len(pairs) == 222
    assert set(range(64)) <= masks


def test_chtenie_round_trip_of_full_unicode_book_preserves_all_cells():
    source = _unicode_sample()
    chtenie, warnings = convert_cells(source, ENCODING_UNICODE, ENCODING_CHTENIE)
    assert warnings == []
    back, warnings2 = convert_cells(chtenie, ENCODING_CHTENIE, ENCODING_UNICODE)
    assert warnings2 == []
    assert back == source


def test_brf_to_chtenie_and_back_preserves_the_book():
    source = _brf_sample()
    chtenie, warnings = convert_cells(source, ENCODING_BRF, ENCODING_CHTENIE)
    assert warnings == []
    back, warnings2 = convert_cells(chtenie, ENCODING_CHTENIE, ENCODING_BRF)
    assert warnings2 == []
    assert back == source


def test_chtenie_rejects_character_outside_its_table():
    with pytest.raises(BrailleTranscodeError) as error:
        chtenie_to_cells("привет € мир")
    assert "кодировке «Чтение»" in str(error.value)
    assert "строка 1" in str(error.value)


def test_transcode_file_chtenie_to_brf_writes_ascii(tmp_path):
    source = tmp_path / "chtenie-probe.txt"
    source.write_bytes("привет мир\r\n".encode("cp866"))
    result = transcode_file(source, tmp_path, source=ENCODING_CHTENIE, target=ENCODING_BRF)
    assert result.ok and result.output_path.name == "chtenie-probe-braille.brf"
    assert result.output_path.read_bytes() == b"PRIWET MIR\r\n"


def test_transcode_file_brf_to_chtenie_writes_cp866(tmp_path):
    source = tmp_path / "book.brf"
    source.write_bytes(b"PRIWET MIR\r\n")
    result = transcode_file(source, tmp_path, source=ENCODING_BRF, target=ENCODING_CHTENIE)
    assert result.ok and result.output_path.name == "book-chtenie.txt"
    assert result.output_path.read_bytes().decode("cp866") == "привет мир\r\n"


def test_cli_chtenie_default_target_is_brf(tmp_path, capsys):
    from brf_converter.cli import main

    source = tmp_path / "chtenie-probe.txt"
    source.write_bytes("привет мир\r\n".encode("cp866"))
    out = tmp_path / "out"
    code = main([str(source), "-o", str(out), "--braille-source", "chtenie"])
    assert code == 0
    assert (out / "chtenie-probe-braille.brf").read_bytes() == b"PRIWET MIR\r\n"
    assert "1 из 1" in capsys.readouterr().out
