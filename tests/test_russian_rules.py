from __future__ import annotations

import pytest

from brf_converter.braille import translate_text
from brf_converter.emphasis import decorate_with_braille_markers
from brf_converter.hyphenation import hyphen_positions
from brf_converter.layout import wrap_brf
from brf_converter.models import BRAILLE_BRF, ConversionOptions
from brf_converter.normalize import normalize_inline
from brf_converter.pipeline import convert_file
from brf_converter.russian_brl import decode_russian_brl


def test_gost_phone_number_does_not_repeat_digit_sign_after_hyphen():
    # ГОСТ Р 58511-2019, примечание к 6.2.3: в телефонном номере
    # цифровой знак ставится один раз в начале, но не после дефисов.
    assert translate_text("8-800-555-35-35") == "#H-HJJ-EEE-CE-CE"
    assert translate_text("8 800 555-35-35") == "#H #HJJ #EEE-CE-CE"
    assert translate_text("+7 (495) 123-45-67") == "6#G <#DIE> #ABC-DE-FG"
    assert translate_text("+7-495-123-45-67") == "6#G-DIE-ABC-DE-FG"
    assert translate_text("8(800)555-35-35") == "#H<HJJ>#EEE-CE-CE"


def test_phone_cue_allows_short_local_number_shapes():
    # Без подписи «123-456-789» можно принять за арифметику; контекст снимает
    # неоднозначность и позволяет применять правило ГОСТ к коротким номерам.
    assert translate_text("Тел. 555-35-35") == "TEL4 #EEE-CE-CE"
    assert translate_text("Тел.: 123-45") == "TEL43 #ABC-DE"
    assert translate_text("Телефон: 123-456-789") == "TELEFON3 #ABC-DEF-GHI"
    assert translate_text("Факс 12-34-56") == "FAKS #AB-CD-EF"
    assert translate_text("495-123-45-67 — телефон.") == "#DIE-ABC-DE-FG- TELEFON4"
    assert translate_text("Мой номер — 12-34-56.") == "MO& NOMER- #AB-CD-EF,4"
    assert translate_text("В телефоне: 555-35-35.") == "W TELEFONE3 #EEE-CE-CE,4"


def test_short_number_chain_without_phone_context_is_not_guessed():
    # Такая запись одинаково возможна как диапазон/арифметика и как телефон;
    # без подписи перевод не меняет цифровые знаки.
    assert translate_text("555-35-35") == "#EEE-#CE-#CE"
    assert translate_text("123-45-67") == "#ABC-#DE-#FG"


def test_media_word_and_previous_sentence_are_not_phone_cues():
    assert translate_text("В телевизоре 100-20-30=50.") == (
        "W TELEWIZORE #AJJ-#BJ-#CJ 7#EJ,4"
    )
    assert translate_text("В телефоне 100-20-30=50.") == (
        "W TELEFONE #AJJ-#BJ-#CJ 7#EJ,4"
    )
    assert translate_text("Телефон: 123-45-67. Код 100-20-30.") == (
        "TELEFON3 #ABC-DE-FG,4 KOD #AJJ-#BJ-#CJ,4"
    )


def test_phone_fix_never_spills_into_adjacent_arithmetic_or_dates():
    assert translate_text("Телефон: 123-45-67 100-20-30=50.") == (
        "TELEFON3 #ABC-DE-FG #AJJ-#BJ-#CJ 7#EJ,4"
    )
    assert translate_text("8-800-555-35-35, 35-35=0.") == (
        "#H-HJJ-EEE-CE-CE,1#CE-#CE 7#J,4"
    )
    assert translate_text("Тел. 123-45-67, 123-45=78.") == (
        "TEL4 #ABC-DE-FG,1#ABC-#DE 7#GH,4"
    )
    assert translate_text("8-800-555-35-35, 555-35=90.") == (
        "#H-HJJ-EEE-CE-CE,1#EEE-#CE 7#IJ,4"
    )
    assert translate_text("8-800-555-35-35 2026-01-01") == (
        "#H-HJJ-EEE-CE-CE #BJBF-#JA-#JA"
    )
    assert translate_text("8-800-555-35-35, 2026-01-01") == (
        "#H-HJJ-EEE-CE-CE,1#BJBF-#JA-#JA"
    )
    assert translate_text("8-800-555-35-35 12-34-56") == (
        "#H-HJJ-EEE-CE-CE #AB-#CD-#EF"
    )
    assert translate_text("Тел. 123-45-67 10-20.") == "TEL4 #ABC-DE-FG #AJ-#BJ,4"


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("5-2=3", "#E-#B 7#C"),
        ("10-20", "#AJ-#BJ"),
        ("2026-2027", "#BJBF-#BJBG"),
        ("2026-01-01", "#BJBF-#JA-#JA"),
        ("100-200-300", "#AJJ-#BJJ-#CJJ"),
        ("100-20-30", "#AJJ-#BJ-#CJ"),
    ],
)
def test_phone_rule_keeps_number_sign_in_arithmetic_ranges_and_dates(source, expected):
    assert translate_text(source) == expected


@pytest.mark.parametrize(
    "source",
    [
        "„кавычки“",
        "“кавычки”",
        "‘одинарные’",
        "‚одинарные‘",
    ],
)
def test_directional_typographic_quotes_have_open_and_close_cells(source):
    # Открывающая — 236 (Braille ASCII «8»), закрывающая — 356 («0»).
    assert translate_text(source) in {
        "8KAW!QKI0",
        "8ODINARN!E0",
    }
    assert translate_text(source).startswith("8")
    assert translate_text(source).endswith("0")


def test_nested_low_high_quotes_are_both_closed():
    assert translate_text("«он сказал: „да“»") == "8ON SKAZAL3 8DA00"
    assert translate_text("“он сказал: „да“”") == "8ON SKAZAL3 8DA00"
    assert translate_text("‘он сказал: ‚да‘’") == "8ON SKAZAL3 8DA00"


def test_typographic_apostrophe_stays_apostrophe_inside_word():
    assert translate_text("rock’n’roll") == ",ROCK'N'ROLL"
    assert "'" in translate_text("Д’Артаньян")
    assert translate_text("students’ books") == ",STUDENTS' BOOKS"
    assert translate_text("‘students’ books’") == "8,STUDENTS' BOOKS0"


def test_numero_and_section_keep_space_before_a_word_but_not_before_a_digit():
    # ГОСТ Р 58511-2019, 6.5.2: знак номера/параграфа ставится перед
    # цифровым знаком без пробела. Перед словом обычный пробел сохраняется.
    assert translate_text("№ документа") == "N DOKUMENTA"
    assert translate_text("§ статьи") == "+ STAT)I"
    assert translate_text("№ 5") == "N#E"
    assert translate_text("§ 5") == "+#E"


def test_emphasis_markers_do_not_break_quote_or_bracket_context():
    for style, marker in (("bold", "]"), ("italic", "_")):
        quoted = decorate_with_braille_markers("„да“", [(0, 4, style)])
        assert translate_text(quoted) == f"{marker}8DA0{marker}"
        bracketed = decorate_with_braille_markers("дом[сада]", [(3, 9, style)])
        assert translate_text(bracketed) == f"DOM{marker},(SADA,){marker}"


def test_phone_number_with_partially_emphasized_digits_keeps_one_digit_sign():
    italic = decorate_with_braille_markers("8-800-555-35-35", [(2, 3, "italic")])
    bold = decorate_with_braille_markers("8-800-555-35-35", [(2, 3, "bold")])
    assert translate_text(italic) == "#H-_H_JJ-EEE-CE-CE"
    assert translate_text(bold) == "#H-]H]JJ-EEE-CE-CE"
    middle = decorate_with_braille_markers("8-800-555-35-35", [(11, 13, "italic")])
    assert translate_text(middle) == "#H-HJJ-EEE-C_E-_CE"


def test_square_brackets_get_recognition_dot_only_where_needed():
    # ГОСТ Р 58511-2019, 6.3.3, примечание 5: точка 6 (клетка «,» BRF)
    # отличает квадратные скобки от «ъ» и «ь»; у пары она симметрична.
    assert translate_text("[привет]") == ",(PRIWET,)"
    assert translate_text("[б]") == ",(B,)"
    assert translate_text("[1]") == "(#A)"
    assert translate_text("[а]") == "(A)"
    assert translate_text("слово[1]") == "SLOWO(#A)"
    assert translate_text("текст [вставка] текст") == "TEKST (WSTAWKA) TEKST"
    assert translate_text("хлеб[") == "HLEB,("
    assert translate_text("сад]") == "SAD,)"


def test_normalize_removes_space_before_closing_parentheses_and_quotes():
    assert normalize_inline("Привет ( мир ) !")[0] == "Привет (мир)!"
    assert normalize_inline("« привет »")[0] == "«привет»"
    assert normalize_inline("( привет ] [ тест )")[0] == "(привет] [тест)"


def test_normalize_does_not_break_space_after_closing_curly_quote():
    # «лапка» U+201C здесь закрывающая; пробел после неё значим.
    assert normalize_inline("Он сказал: „да“ и ушёл.")[0] == "Он сказал: „да“ и ушёл."


def test_phone_fix_keeps_hyphenation_positions_aligned():
    source = (
        "Тел.: 8 (800) 555-35-35. Он сказал: „да“. [привет]. "
        "Рентгеноэлектрокардиографический аппарат."
    )
    translated = translate_text(source)
    assert "#EEE-CE-CE" in translated
    assert "8DA04" in translated
    assert ",(PRIWET,)" in translated
    marks, messages = hyphen_positions([source], [translated])
    assert messages == []
    assert marks[0]
    lines = wrap_brf(translated, width=30, hyphen_positions=marks[0])
    assert all(len(line) <= 30 for line in lines)
    assert any(line.endswith("-") for line in lines)
    assert "".join(lines).replace("-", "") != ""


def test_pipeline_writes_gost_phone_and_quotes_to_russian_brl(tmp_path):
    source = tmp_path / "проверка.txt"
    source.write_text(
        "Тел.: 8 (800) 555-35-35. Он сказал: „да“. [привет]\r\n",
        encoding="utf-8-sig",
    )
    options = ConversionOptions(
        braille_format=BRAILLE_BRF,
        page_numbers=False,
        table_of_contents=False,
        heading_separators=False,
        hyphenate=False,
    )
    brf = convert_file(source, tmp_path / "brf", options=options)
    assert brf.ok and brf.brf_path
    assert "#H <#HJJ> #EEE-CE-CE" in brf.brf_path.read_text("ascii")
    assert "8DA04" in brf.brf_path.read_text("ascii")
    assert ",(PRIWET,)" in brf.brf_path.read_text("ascii")

    brl = convert_file(source, tmp_path / "brl")
    assert brl.ok and brl.russian_brl_path
    decoded = decode_russian_brl(brl.russian_brl_path.read_bytes())
    assert "#H <#HJJ> #EEE-CE-CE" in decoded
    assert "8DA04" in decoded
    assert ",(PRIWET,)" in decoded
