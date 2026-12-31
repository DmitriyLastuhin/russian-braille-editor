from __future__ import annotations

import zipfile
from pathlib import Path

from brf_converter.extractors.dispatch import extract_document
from tests import factory


def test_docx_paragraph_text_skips_nested_textbox_paragraphs():
    from docx import Document
    from docx.oxml import parse_xml
    from docx.oxml.ns import nsdecls
    from docx.text.paragraph import Paragraph
    from brf_converter.extractors.docx import _paragraph_text

    doc = Document()
    element = parse_xml(
        f'<w:p {nsdecls("w")}>'
        '<w:r><w:t>Основной текст.</w:t></w:r>'
        '<w:r><w:drawing><w:txbxContent><w:p><w:r>'
        '<w:t>Вложенная надпись.</w:t>'
        '</w:r></w:p></w:txbxContent></w:drawing></w:r>'
        '</w:p>'
    )
    doc.element.body.append(element)
    paragraph = Paragraph(element, doc)
    text, spans = _paragraph_text(
        paragraph,
        inline_footnotes=True,
        footnotes={},
        endnotes={},
    )
    assert text == "Основной текст."
    assert spans == []


def test_docx_textbox_content_is_added_once_after_host_paragraph(tmp_path):
    from docx import Document
    from docx.oxml import parse_xml
    from docx.oxml.ns import nsdecls
    from brf_converter.extractors.docx import extract_docx

    doc = Document()
    element = parse_xml(
        f'<w:p {nsdecls("w")} xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006">'
        '<w:r><w:t>Основной абзац.</w:t></w:r>'
        '<w:r><mc:AlternateContent>'
        '<mc:Choice Requires="wps"><w:drawing><w:txbxContent><w:p>'
        '<w:r><w:t>Текст плавающей надписи.</w:t></w:r>'
        '</w:p></w:txbxContent></w:drawing></mc:Choice>'
        '<mc:Fallback><w:pict><w:txbxContent><w:p>'
        '<w:r><w:t>Текст плавающей надписи.</w:t></w:r>'
        '</w:p></w:txbxContent></w:pict></mc:Fallback>'
        '</mc:AlternateContent></w:r>'
        '</w:p>'
    )
    doc.element.body.append(element)
    path = tmp_path / "textbox.docx"
    doc.save(path)
    extracted = extract_docx(path)
    assert [block.text for block in extracted.blocks] == [
        "Основной абзац.",
        "Текст плавающей надписи.",
    ]
    assert extracted.warnings == []


def kinds(ex):
    return [b.kind for b in ex.blocks]


def texts(ex):
    return [b.text for b in ex.blocks]


def test_plain_text_paragraphs_and_wrapped_lines(tmp_path):
    path = factory.make_txt(tmp_path / "book.txt")
    ex = extract_document(path)
    assert len(ex.blocks) == 3
    assert ex.blocks[1].text == (
        "Второй абзац: «цитата» — и тире. Он переносится на следующую строку файла."
    )
    assert all(b.kind == "paragraph" for b in ex.blocks)


def test_utf16_and_cp1251_decoding(tmp_path):
    text = "Проверка кодировки: ёлка, мир!"
    utf16 = tmp_path / "u16.txt"
    utf16.write_bytes(text.encode("utf-16"))
    assert texts(extract_document(utf16)) == [text]
    cp = tmp_path / "cp1251.txt"
    cp.write_bytes(text.encode("cp1251"))
    got = texts(extract_document(cp))[0]
    assert "ёлка" in got and "Проверка" in got


def test_docx_structure(tmp_path):
    path = factory.make_docx(tmp_path / "book.docx")
    ex = extract_document(path)
    assert ex.blocks[0] == ex.blocks[0].__class__("heading", "Глава 1. Проверка DOCX", 1)
    list_items = [b.text for b in ex.blocks if b.kind == "list_item"]
    assert list_items[0].startswith("• ")
    assert "1. Первый нумерованный пункт" in list_items
    assert "2. Второй нумерованный пункт" in list_items
    flat = "\n".join(texts(ex))
    assert "Товар — Хлеб; Цена — 50 рублей." in flat
    assert "ё" in flat and "https://example.com/test_1" in flat


def test_docx_keeps_italic_range(tmp_path):
    ex = extract_document(factory.make_docx(tmp_path / "book.docx"))
    paragraph = next(b for b in ex.blocks if b.kind == "paragraph")
    assert paragraph.emphasis
    start, end, style = paragraph.emphasis[0]
    assert style == "italic"
    assert paragraph.text[start:end] == "курсивный фрагмент"


def test_pdf_columns_repeated_headers_and_hyphen(tmp_path):
    path = factory.make_pdf(tmp_path / "book.pdf")
    ex = extract_document(path)
    flat = "\n".join(texts(ex))
    assert "Тестовая книга" not in flat
    assert "Страница 1" not in flat
    assert "которое разорвано переносом" in flat
    assert "Глава 2. Две колонки" in flat
    assert flat.index("ЛЕВАЯ КОЛОНКА") < flat.index("ПРАВАЯ КОЛОНКА")
    # No interleaving of column paragraphs.
    assert flat.count("ЛЕВАЯ КОЛОНКА") == 7
    assert flat.count("ПРАВАЯ КОЛОНКА") == 7


def test_html_structure_and_nested_list(tmp_path):
    path = factory.make_html(tmp_path / "article.html")
    ex = extract_document(path)
    flat = "\n".join(texts(ex))
    assert "Заголовок статьи" in flat
    assert "Навигация" not in flat
    assert "alert" not in flat
    assert "Первый пунктВложенный пункт" not in flat
    assert "• Вложенный пункт" in texts(ex)
    assert "Имя — А; Значение — 1." in flat


def test_html_keeps_bold_span(tmp_path):
    ex = extract_document(factory.make_html(tmp_path / "article.html"))
    paragraph = next(b for b in ex.blocks if b.kind == "paragraph")
    assert any(
        paragraph.text[start:end] == "выделением" and style == "bold"
        for start, end, style in paragraph.emphasis
    )


def test_markdown(tmp_path):
    ex = extract_document(factory.make_md(tmp_path / "doc.md"))
    assert ex.blocks[0].kind == "heading"
    assert "**" not in "\n".join(texts(ex))
    assert "`" not in "\n".join(texts(ex))
    assert "quote" in kinds(ex)


def test_epub_order_without_nav(tmp_path):
    ex = extract_document(factory.make_epub(tmp_path / "book.epub"))
    flat = texts(ex)
    assert flat[0] == "Глава 1. EPUB"
    assert flat.index("Глава 1. EPUB") < flat.index("Глава 2")
    assert "Навигация" not in "\n".join(flat)
    assert not any("не содержит текста" in w for w in ex.warnings)


def test_fb2_verses_notes_and_table(tmp_path):
    ex = extract_document(factory.make_fb2(tmp_path / "book.fb2"))
    assert "verse" in kinds(ex)
    flat = "\n".join(texts(ex))
    assert "Стих первый," in flat and "стих второй." in flat
    assert "Первое примечание." in flat
    assert flat.count("Примечания") == 1
    assert "Строка 1. Ячейка 1; Ячейка 2." in flat


def test_odt_footnote_and_list(tmp_path):
    ex = extract_document(factory.make_odt(tmp_path / "book.odt"))
    flat = "\n".join(texts(ex))
    assert "Первый абзац ODT с выделением и буквой ё." in flat
    assert "Абзац с примечанием[1]." in flat
    assert "1. Текст примечания." in flat
    assert "list_item" in kinds(ex)


def test_odt_footnote_can_be_inlined(tmp_path):
    ex = extract_document(factory.make_odt(tmp_path / "book.odt"), inline_footnotes=True)
    flat = "\n".join(texts(ex))
    assert "Абзац с примечанием (сноска: Текст примечания.)." in flat
    assert "1. Текст примечания." not in flat


def test_odt_keeps_bold_span_from_automatic_style(tmp_path):
    content = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<office:document-content '
        'xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
        'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0" '
        'xmlns:style="urn:oasis:names:tc:opendocument:xmlns:style:1.0" '
        'xmlns:fo="urn:oasis:names:tc:opendocument:xmlns:xsl-fo-compatible:1.0">'
        "<office:automatic-styles><style:style style:name=\"T1\" style:family=\"text\">"
        '<style:text-properties fo:font-weight="bold"/></style:style>'
        "</office:automatic-styles><office:body><office:text>"
        '<text:p>Это <text:span text:style-name="T1">жирный</text:span> текст.</text:p>'
        "</office:text></office:body></office:document-content>"
    )
    path = tmp_path / "emph.odt"
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("mimetype", "application/vnd.oasis.opendocument.text")
        zf.writestr("content.xml", content)
    ex = extract_document(path)
    block = ex.blocks[0]
    assert block.text == "Это жирный текст."
    assert block.emphasis == [(4, 10, "bold")]


def test_xlsx_and_pptx(tmp_path):
    xlsx = extract_document(factory.make_xlsx(tmp_path / "table.xlsx"))
    flat = "\n".join(texts(xlsx))
    assert "Лист «Цены»" in flat
    assert "Товар — Хлеб; Цена — 50; Примечание — свежий." in flat
    pptx = extract_document(factory.make_pptx(tmp_path / "slides.pptx"))
    flat = "\n".join(texts(pptx))
    assert "Слайд 1" in flat and "Первый слайд" in flat
    assert "Текст второго слайда." in flat
    assert "Ключ — А; Значение — 1." in flat


def test_simple_rtf(tmp_path):
    ex = extract_document(factory.make_legacy_rtf(tmp_path / "legacy.rtf"))
    assert "Привет, мир!" in texts(ex)
    assert "Елка" in texts(ex)


def test_legacy_binary_doc_without_microsoft_word():
    fixture = Path(__file__).parent / "fixtures" / "legacy_sample.doc"
    ex = extract_document(fixture)
    flat = "\n".join(texts(ex))
    assert "This is a test." in flat
    assert "This is bold, italic, and underlined." in flat
    assert "The end." in flat


def test_pdf_without_text_layer_reports_clear_error(tmp_path):
    import pymupdf

    path = tmp_path / "scan.pdf"
    doc = pymupdf.open()
    doc.new_page()
    doc.save(str(path))
    doc.close()
    try:
        extract_document(path)
    except ValueError as exc:
        assert "текстовый слой" in str(exc)
    else:
        raise AssertionError("blank PDF must be rejected")
