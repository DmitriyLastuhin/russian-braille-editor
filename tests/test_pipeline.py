from __future__ import annotations

import zipfile
from pathlib import Path

import pytest

from brf_converter.extractors.dispatch import SUPPORTED_EXTENSIONS
from brf_converter.models import (
    BRAILLE_BRF,
    ConversionError,
    ConversionOptions,
)
from brf_converter.pipeline import convert_file, convert_many
from brf_converter.pipeline import prepare_blocks
from brf_converter.russian_brl import decode_russian_brl, validate_russian_brl
from brf_converter.validator import (
    validate_brf,
    validate_clean_text,
    validate_emotion_text,
)
from tests import factory


MAKERS = {
    ".txt": factory.make_txt,
    ".docx": factory.make_docx,
    ".pdf": factory.make_pdf,
    ".html": factory.make_html,
    ".md": factory.make_md,
    ".epub": factory.make_epub,
    ".fb2": factory.make_fb2,
    ".odt": factory.make_odt,
    ".xlsx": factory.make_xlsx,
    ".pptx": factory.make_pptx,
    ".rtf": factory.make_legacy_rtf,
}


def all_outputs(**kwargs):
    """Параметры прежних проверок: стандартный BRF и оба дополнительных TXT."""

    kwargs.setdefault("braille_format", BRAILLE_BRF)
    kwargs.setdefault("output_clean_text", True)
    kwargs.setdefault("output_emotion_text", True)
    return ConversionOptions(**kwargs)


@pytest.mark.parametrize("suffix,maker", list(MAKERS.items()))
def test_all_formats_end_to_end(tmp_path, suffix, maker):
    source = maker(tmp_path / ("входной" + suffix))
    default = convert_file(source, tmp_path / "out")
    assert default.ok
    assert default.russian_brl_path and default.russian_brl_path.exists()
    assert default.brf_path is None
    assert default.text_path is None
    assert default.emotion_path is None
    russian_brl = default.russian_brl_path.read_bytes()
    assert validate_russian_brl(russian_brl, allow_form_feed=True) == []
    assert validate_brf(
        decode_russian_brl(russian_brl), allow_form_feed=True
    ) == []
    assert default.line_count > 0

    result = convert_file(source, tmp_path / "all", options=all_outputs())
    assert result.ok
    assert result.brf_path and result.brf_path.exists()
    assert result.text_path and result.text_path.exists()
    assert result.emotion_path and result.emotion_path.exists()
    assert result.russian_brl_path is None
    data = result.brf_path.read_bytes()
    assert data
    text = data.decode("ascii")
    assert validate_brf(text, allow_form_feed=True) == []
    assert not any(ord(ch) > 127 for ch in text)
    assert validate_clean_text(result.text_path.read_text("utf-8-sig")) == []
    assert validate_emotion_text(result.emotion_path.read_bytes().decode("utf-8")) == []
    assert result.line_count > 0
    # Source file must stay unchanged.
    assert source.stat().st_size > 0


def test_no_blank_lines_and_exact_line_width(tmp_path):
    source = factory.make_docx(tmp_path / "book.docx")
    result = convert_file(source, tmp_path / "out", options=all_outputs())
    text = result.brf_path.read_bytes().decode("ascii")
    assert text.endswith("\r\n")
    lines = text.split("\r\n")[:-1]
    assert lines and all(line for line in lines)
    assert all(len(line) <= 40 for line in lines)
    assert not any(line.strip() == "" for line in lines)


def test_detailed_mode_adds_capital_signs(tmp_path):
    source = factory.make_txt(tmp_path / "book.txt")
    default = convert_file(source, tmp_path / "a", options=all_outputs())
    detailed = convert_file(
        source,
        tmp_path / "b",
        options=all_outputs(capital_mode="detailed"),
    )
    assert default.brf_path.read_text("ascii") != detailed.brf_path.read_text("ascii")
    assert "^" in detailed.brf_path.read_text("ascii")


def test_hyphenation_is_on_by_default_and_can_be_disabled(tmp_path):
    source = tmp_path / "long-word.txt"
    source.write_text("Рентгеноэлектрокардиографический\n", encoding="utf-8-sig")
    with_hyphenation = convert_file(
        source, tmp_path / "a", options=all_outputs(width=30)
    )
    without = convert_file(
        source,
        tmp_path / "b",
        options=all_outputs(width=30, hyphenate=False),
    )
    assert with_hyphenation.ok and without.ok
    hyphen_text = with_hyphenation.brf_path.read_text("ascii")
    plain_text = without.brf_path.read_text("ascii")
    assert "-" in hyphen_text
    assert "-" not in plain_text
    assert hyphen_text != plain_text


def test_emphasis_markers_are_added_to_brf(tmp_path):
    source = factory.make_docx(tmp_path / "book.docx")
    result = convert_file(source, tmp_path / "out", options=all_outputs())
    text = result.brf_path.read_text("ascii")
    assert "_KURSIWN!& FRAGMENT_" in text
    without = convert_file(
        source,
        tmp_path / "plain",
        options=all_outputs(emphasis=False),
    )
    assert "_KURSIWN!& FRAGMENT_" not in without.brf_path.read_text("ascii")


def test_odt_footnotes_are_inline_by_default(tmp_path):
    source = factory.make_odt(tmp_path / "book.odt")
    inline = convert_file(source, tmp_path / "inline", options=all_outputs())
    clean = inline.text_path.read_text("utf-8-sig")
    assert "Абзац с примечанием (сноска: Текст примечания.)." in clean
    assert "[1]" not in clean
    at_end = convert_file(
        source,
        tmp_path / "end",
        options=all_outputs(inline_footnotes=False),
    )
    end_clean = at_end.text_path.read_text("utf-8-sig")
    assert "Абзац с примечанием[1]." in end_clean
    assert "1. Текст примечания." in end_clean


def test_docx_footnote_is_inserted_at_reference(tmp_path):
    source = factory.make_docx_with_footnote(tmp_path / "book.docx")
    result = convert_file(
        source,
        tmp_path / "inline",
        options=all_outputs(table_of_contents=False, page_numbers=False),
    )
    clean = result.text_path.read_text("utf-8-sig")
    assert clean.strip() == (
        "Текст со сноской (сноска: Текст сноски.) и продолжение."
    )
    assert "Примечания" not in clean
    at_end = convert_file(
        source,
        tmp_path / "end",
        options=all_outputs(
            inline_footnotes=False,
            table_of_contents=False,
            page_numbers=False,
        ),
    )
    end_clean = at_end.text_path.read_text("utf-8-sig")
    assert "Текст со сноской и продолжение." in end_clean
    assert "Примечания" in end_clean
    assert "Текст сноски." in end_clean


def test_contents_and_page_numbers(tmp_path):
    source = tmp_path / "book.md"
    source.write_text(
        "# Глава первая\n\nПервый абзац.\n\n## Раздел второй\n\nВторой абзац.\n",
        encoding="utf-8",
    )
    result = convert_file(
        source,
        tmp_path / "pages",
        options=all_outputs(page_numbers=True, lines_per_page=8),
    )
    text = result.brf_path.read_text("ascii")
    assert "OGLAWLENIE" in text
    assert "GLAWA PERWA$ - #A" in text
    assert "\f" in text
    assert text.splitlines()[0].rstrip().endswith("#A")
    assert validate_brf(text, allow_form_feed=True) == []
    without_toc = convert_file(
        source,
        tmp_path / "no-toc",
        options=all_outputs(table_of_contents=False),
    )
    assert "OGLAWLENIE" not in without_toc.brf_path.read_text("ascii")


def test_contents_lists_later_page_numbers(tmp_path):
    source = tmp_path / "book.md"
    source.write_text(
        "# Глава первая\n\nПервый абзац один.\n\nВторой абзац два.\n\n"
        "Третий абзац три.\n\nЧетвёртый абзац четыре.\n\n"
        "# Глава вторая\n\nПятый абзац пять.\n",
        encoding="utf-8",
    )
    result = convert_file(
        source,
        tmp_path / "out",
        options=all_outputs(
            lines_per_page=8, hyphenate=False, width=40
        ),
    )
    text = result.brf_path.read_text("ascii")
    assert "GLAWA PERWA$ - #A" in text
    assert "GLAWA WTORA$ - #B" in text


def test_width_and_indent_options(tmp_path):
    source = factory.make_txt(tmp_path / "book.txt")
    result = convert_file(
        source,
        tmp_path / "out",
        options=all_outputs(
            width=32,
            paragraph_indent=0,
            heading_separators=False,
            page_numbers=False,
        ),
    )
    lines = result.brf_path.read_text("ascii").splitlines()
    assert max(map(len, lines)) <= 32
    assert not lines[0].startswith("  ")
    assert "-" * 32 not in lines


def test_second_conversion_gets_unique_name(tmp_path):
    source = factory.make_txt(tmp_path / "book.txt")
    first = convert_file(source, tmp_path / "out", options=all_outputs())
    second = convert_file(source, tmp_path / "out", options=all_outputs())
    assert first.brf_path != second.brf_path
    assert second.brf_path.exists()
    assert first.brf_path.exists()


def test_edited_blocks_are_used_without_changing_source(tmp_path):
    source = factory.make_txt(tmp_path / "book.txt")
    options = all_outputs(
        table_of_contents=False,
        page_numbers=False,
        hyphenate=False,
    )
    blocks, warnings = prepare_blocks(source, options)
    original = blocks[0].text
    assert blocks[0].kind == "paragraph"
    blocks[0] = blocks[0].__class__(
        kind="heading",
        text="Исправленный заголовок",
        level=2,
        emphasis=[],
    )
    result = convert_file(
        source,
        tmp_path / "out",
        options=options,
        prepared_blocks=blocks,
        prepared_warnings=warnings,
    )
    clean = result.text_path.read_text("utf-8-sig")
    lines = clean.splitlines()
    assert lines[0] == "Исправленный заголовок"
    assert original not in clean
    assert "Исправленный заголовок" in clean
    assert "Второй абзац" in clean
    assert source.read_text("utf-8") != clean


def test_prepared_document_without_edits_matches_normal_conversion(tmp_path):
    source = factory.make_docx(tmp_path / "book.docx")
    options = all_outputs(overwrite=True)
    normal = convert_file(source, tmp_path / "normal", options=options)
    blocks, warnings = prepare_blocks(source, options)
    prepared = convert_file(
        source,
        tmp_path / "prepared",
        options=options,
        prepared_blocks=blocks,
        prepared_warnings=warnings,
    )
    assert normal.brf_path.read_bytes() == prepared.brf_path.read_bytes()
    assert normal.text_path.read_bytes() == prepared.text_path.read_bytes()
    assert normal.emotion_path.read_bytes() == prepared.emotion_path.read_bytes()


def test_convert_many_uses_matching_prepared_blocks(tmp_path):
    source = factory.make_txt(tmp_path / "book.txt")
    options = all_outputs(table_of_contents=False, page_numbers=False)
    blocks, warnings = prepare_blocks(source, options)
    blocks[0] = blocks[0].__class__(kind="paragraph", text="Новый первый абзац.")
    results = convert_many(
        [source],
        tmp_path / "out",
        options=options,
        prepared_blocks={source.resolve(): (blocks, warnings)},
    )
    assert results[0].ok
    clean = results[0].text_path.read_text("utf-8-sig")
    assert clean.startswith("Новый первый абзац.\n")


def test_convert_many_preserves_nested_output_structure(tmp_path):
    source_root = tmp_path / "Книги"
    nested = source_root / "Роман" / "Глава 1"
    nested.mkdir(parents=True)
    source = nested / "Том 1.txt"
    source.write_text("Текст главы.\n", encoding="utf-8")
    output = tmp_path / "Готово"
    options = all_outputs(table_of_contents=False, page_numbers=False)
    results = convert_many(
        [source],
        output,
        options=options,
        relative_dirs={source.resolve(): Path("Книги") / "Роман" / "Глава 1"},
    )
    assert results[0].ok
    expected_dir = output / "Книги" / "Роман" / "Глава 1"
    assert results[0].brf_path == expected_dir / "Том 1-braille.brf"
    assert results[0].text_path == expected_dir / "Том 1-text.txt"
    assert results[0].emotion_path == expected_dir / "Том 1-emotion.txt"
    assert all(p.exists() for p in (
        results[0].brf_path,
        results[0].text_path,
        results[0].emotion_path,
    ))


def test_convert_many_rejects_parent_traversal_in_relative_dirs(tmp_path):
    source = factory.make_txt(tmp_path / "book.txt")
    results = convert_many(
        [source],
        tmp_path / "out",
        options=all_outputs(table_of_contents=False, page_numbers=False),
        relative_dirs={source.resolve(): Path("..") / "outside"},
    )
    assert not results[0].ok
    assert "относительный путь" in results[0].message


def test_overwrite_uses_same_name(tmp_path):
    source = factory.make_txt(tmp_path / "book.txt")
    first = convert_file(source, tmp_path / "out", options=all_outputs())
    second = convert_file(
        source, tmp_path / "out", options=all_outputs(overwrite=True)
    )
    assert first.brf_path == second.brf_path


def test_footnotes_can_be_disabled(tmp_path):
    source = factory.make_odt(tmp_path / "book.odt")
    result = convert_file(
        source,
        tmp_path / "out",
        options=all_outputs(include_footnotes=False),
    )
    clean = result.text_path.read_text("utf-8-sig")
    assert "Текст примечания." not in clean
    assert "[1]" not in clean
    assert "Текст примечания." not in result.emotion_path.read_text("utf-8")


def test_bad_input_errors(tmp_path):
    with pytest.raises(ConversionError):
        convert_file(tmp_path / "missing.docx", tmp_path / "out")
    bad = tmp_path / "bad.txt"
    bad.write_bytes(b"")
    with pytest.raises(ConversionError):
        convert_file(bad, tmp_path / "out")


def test_many_collects_errors_and_successes(tmp_path):
    good = factory.make_txt(tmp_path / "good.txt")
    bad = tmp_path / "bad.xyz"
    bad.write_text("неизвестный формат", encoding="utf-8")
    results = convert_many([good, bad], tmp_path / "out")
    assert len(results) == 2
    assert results[0].ok and not results[1].ok


def test_legacy_doc_end_to_end(tmp_path):
    fixture = Path(__file__).parent / "fixtures" / "legacy_sample.doc"
    result = convert_file(fixture, tmp_path / "out", options=all_outputs())
    assert result.ok
    assert result.brf_path and result.brf_path.exists()
    assert validate_brf(
        result.brf_path.read_text("ascii"), allow_form_feed=True
    ) == []


def test_disabled_footnotes_do_not_delete_bracketed_text_or_real_heading(tmp_path):
    source = factory.make_odt(tmp_path / "notes.odt")
    with zipfile.ZipFile(source) as archive:
        entries = {info.filename: archive.read(info.filename) for info in archive.infolist()}
    old = "Первый абзац ODT".encode("utf-8")
    new = "В [2024] году первый абзац ODT".encode("utf-8")
    entries["content.xml"] = entries["content.xml"].replace(old, new)
    with zipfile.ZipFile(source, "w") as archive:
        for name, data in entries.items():
            archive.writestr(name, data)

    result = convert_file(
        source,
        tmp_path / "out",
        options=all_outputs(include_footnotes=False),
    )
    clean = result.text_path.read_text("utf-8-sig")
    assert "В [2024] году первый абзац ODT" in clean
    assert "Текст примечания." not in clean
    assert "Абзац с примечанием." in clean
    assert "[1]" not in clean

    markdown = tmp_path / "real-heading.md"
    markdown.write_text("# Примечания\n\nОбычный текст без сносок.\n", encoding="utf-8")
    without_notes = convert_file(
        markdown,
        tmp_path / "md-out",
        options=all_outputs(include_footnotes=False),
    )
    assert "Примечания" in without_notes.text_path.read_text("utf-8-sig")
