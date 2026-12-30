from __future__ import annotations

import html
import zipfile
from pathlib import Path


def make_txt(path: Path) -> Path:
    path.write_text(
        "Первый абзац с текстом и буквой ё.\n"
        "\n"
        "Второй абзац: «цитата» — и тире. Он переносится\n"
        "на следующую строку файла.\n"
        "\n"
        "Третий абзац.\n",
        encoding="utf-8",
    )
    return path


def make_docx(path: Path) -> Path:
    from docx import Document
    from docx.shared import Pt
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    doc = Document()
    doc.add_heading("Глава 1. Проверка DOCX", level=1)
    p = doc.add_paragraph()
    p.add_run("Первый абзац: ")
    p.add_run("курсивный фрагмент").italic = True
    p.add_run(" и буква ё. Число 2026, адрес https://example.com/test_1.")
    doc.add_paragraph("Второй абзац с «кавычками» — и длинным тире.")
    doc.add_heading("Подраздел", level=2)
    doc.add_paragraph("Пункт маркированного списка", style="List Bullet")
    doc.add_paragraph("Ещё один пункт", style="List Bullet")
    doc.add_paragraph("Первый нумерованный пункт", style="List Number")
    doc.add_paragraph("Второй нумерованный пункт", style="List Number")
    table = doc.add_table(rows=3, cols=2)
    table.style = "Table Grid"
    headers = ["Товар", "Цена"]
    values = [["Хлеб", "50 рублей"], ["Молоко", "80 рублей"]]
    for j, text in enumerate(headers):
        cell = table.cell(0, j)
        cell.text = text
        for run in cell.paragraphs[0].runs:
            run.bold = True
    for i, row in enumerate(values, 1):
        for j, text in enumerate(row):
            table.cell(i, j).text = text
    # Mark the first row as a repeating header in OOXML.
    trPr = table.rows[0]._tr.get_or_add_trPr()
    header_flag = OxmlElement("w:tblHeader")
    trPr.append(header_flag)
    doc.save(str(path))
    return path


def make_pdf(path: Path) -> Path:
    import pymupdf

    fontfile = r"C:\Windows\Fonts\arial.ttf"
    doc = pymupdf.open()

    def add_page(page_no: int, columns: bool = False) -> None:
        page = doc.new_page(width=595, height=842)
        page.insert_font(fontname="F0", fontfile=fontfile)
        page.insert_text((50, 40), "Тестовая книга", fontname="F0", fontsize=8)
        page.insert_text((270, 815), f"Страница {page_no}", fontname="F0", fontsize=8)
        if page_no == 1:
            page.insert_text((50, 100), "Глава 1. Начало", fontname="F0", fontsize=18)
            text = (
                "Это первый абзац PDF с русским текстом и буквой ё. "
                "Он занимает несколько строк и должен быть собран в один абзац. "
                "В нём есть слово, ко-\n"
                "торое разорвано переносом."
            )
            page.insert_textbox(pymupdf.Rect(50, 130, 545, 400), text, fontname="F0", fontsize=11)
            page.insert_textbox(
                pymupdf.Rect(50, 420, 545, 650),
                "Второй абзац. Он содержит «кавычки», длинное тире — и многоточие…",
                fontname="F0",
                fontsize=11,
            )
        elif columns:
            page.insert_text((50, 100), "Глава 2. Две колонки", fontname="F0", fontsize=18)
            left = "ЛЕВАЯ КОЛОНКА. Первый абзац левой колонки. " * 7
            right = "ПРАВАЯ КОЛОНКА. Первый абзац правой колонки. " * 7
            page.insert_textbox(pymupdf.Rect(50, 140, 280, 760), left, fontname="F0", fontsize=10)
            page.insert_textbox(pymupdf.Rect(315, 140, 545, 760), right, fontname="F0", fontsize=10)
        else:
            page.insert_text((50, 100), "Глава 3. Продолжение", fontname="F0", fontsize=18)
            page.insert_textbox(
                pymupdf.Rect(50, 130, 545, 600),
                "Третий абзац на второй странице. Он не должен содержать колонтитул и номер страницы.",
                fontname="F0",
                fontsize=11,
            )

    add_page(1)
    add_page(2, columns=True)
    add_page(3)
    doc.save(str(path))
    doc.close()
    return path


def make_html(path: Path) -> Path:
    path.write_text(
        "<!doctype html><html><head><title>Заголовок</title>"
        "<script>alert('шум')</script><style>p{color:red}</style></head><body>"
        "<nav>Навигация</nav><h1>Заголовок статьи</h1>"
        "<p>Первый абзац с <strong>выделением</strong> и буквой ё.</p>"
        "<h2>Подраздел</h2><ul><li>Первый пункт<ul><li>Вложенный пункт</li></ul></li>"
        "<li>Второй пункт</li></ul>"
        "<table><thead><tr><th>Имя</th><th>Значение</th></tr></thead>"
        "<tbody><tr><td>А</td><td>1</td></tr></tbody></table>"
        "<p>Текст после таблицы.</p></body></html>",
        encoding="utf-8",
    )
    return path


def make_md(path: Path) -> Path:
    path.write_text(
        "# Заголовок\n\nАбзац с **жирным** и `кодом`.\n\n"
        "- Первый пункт\n- Второй пункт\n\n> Цитата.\n",
        encoding="utf-8",
    )
    return path


def make_epub(path: Path) -> Path:
    from ebooklib import epub

    book = epub.EpubBook()
    book.set_identifier("emotion-test-1")
    book.set_title("Книга для проверки")
    book.set_language("ru")
    chapter = epub.EpubHtml(title="Глава 1", file_name="chap1.xhtml", lang="ru")
    chapter.content = (
        "<html><body><h1>Глава 1. EPUB</h1>"
        "<p>Первый абзац EPUB с буквой ё.</p>"
        "<p>Второй абзац EPUB.</p></body></html>"
    )
    chapter2 = epub.EpubHtml(title="Глава 2", file_name="chap2.xhtml", lang="ru")
    chapter2.content = "<html><body><h1>Глава 2</h1><p>Текст второй главы.</p></body></html>"
    nav = epub.EpubNav()
    book.add_item(chapter)
    book.add_item(chapter2)
    book.add_item(nav)
    book.toc = (chapter, chapter2)
    book.spine = ["nav", chapter, chapter2]
    epub.write_epub(str(path), book)
    return path


def make_fb2(path: Path) -> Path:
    path.write_text(
        '<?xml version="1.0" encoding="utf-8"?>'
        '<FictionBook xmlns="http://www.gribuser.ru/xml/fictionbook/2.0" '
        'xmlns:l="http://www.w3.org/1999/xlink">'
        "<description><title-info><book-title>Тест FB2</book-title>"
        "<author><first-name>Иван</first-name><last-name>Тестов</last-name></author>"
        "</title-info></description>"
        "<body><title><p>Тест FB2</p></title>"
        "<section><title><p>Глава 1</p></title>"
        "<p>Первый абзац FB2 с буквой ё.</p>"
        "<poem><stanza><v>Стих первый,</v><v>стих второй.</v></stanza></poem>"
        "<table><tr><td>Ячейка 1</td><td>Ячейка 2</td></tr></table>"
        "</section></body>"
        '<body name="notes"><title><p>Примечания</p></title>'
        '<section><p id="n1">Первое примечание.</p></section></body>'
        "</FictionBook>",
        encoding="utf-8",
    )
    return path


def make_odt(path: Path) -> Path:
    content = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<office:document-content xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
        'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0" '
        'xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0" office:version="1.2">'
        "<office:body><office:text>"
        '<text:h text:outline-level="1">Глава 1. ODT</text:h>'
        "<text:p>Первый абзац ODT с <text:span>выделением</text:span> и буквой ё.</text:p>"
        "<text:list><text:list-item><text:p>Первый пункт списка</text:p></text:list-item>"
        "<text:list-item><text:p>Второй пункт списка</text:p></text:list-item></text:list>"
        "<table:table><table:table-header-rows><table:table-row>"
        "<table:table-cell><text:p>Ключ</text:p></table:table-cell>"
        "<table:table-cell><text:p>Значение</text:p></table:table-cell>"
        "</table:table-row></table:table-header-rows>"
        "<table:table-row><table:table-cell><text:p>А</text:p></table:table-cell>"
        "<table:table-cell><text:p>1</text:p></table:table-cell></table:table-row></table:table>"
        '<text:p>Абзац с примечанием<text:note text:id="ftn1"><text:note-citation>1</text:note-citation>'
        '<text:note-body><text:p>Текст примечания.</text:p></text:note-body></text:note>.</text:p>'
        "</office:text></office:body></office:document-content>"
    )
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("mimetype", "application/vnd.oasis.opendocument.text", compress_type=zipfile.ZIP_STORED)
        zf.writestr("content.xml", content)
    return path


def make_xlsx(path: Path) -> Path:
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "Цены"
    ws.append(["Товар", "Цена", "Примечание"])
    ws.append(["Хлеб", 50, "свежий"])
    ws.append(["Молоко", 80, None])
    wb.save(str(path))
    return path


def make_pptx(path: Path) -> Path:
    from pptx import Presentation
    from pptx.util import Inches

    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[1])
    slide.shapes.title.text = "Первый слайд"
    slide.placeholders[1].text = "Первый пункт\nВторой пункт"
    slide2 = prs.slides.add_slide(prs.slide_layouts[5])
    slide2.shapes.title.text = "Второй слайд"
    textbox = slide2.shapes.add_textbox(Inches(1), Inches(2), Inches(7), Inches(2))
    textbox.text_frame.text = "Текст второго слайда."
    table = slide2.shapes.add_table(2, 2, Inches(1), Inches(4), Inches(6), Inches(1.5)).table
    table.cell(0, 0).text = "Ключ"
    table.cell(0, 1).text = "Значение"
    table.cell(1, 0).text = "А"
    table.cell(1, 1).text = "1"
    prs.save(str(path))
    return path


def make_legacy_rtf(path: Path) -> Path:
    # Deliberately simple: Word's code-page escapes will be tested separately.
    rtf = (
        r"{\rtf1\ansi\ansicpg1251\deff0{\fonttbl{\f0 Times New Roman;}}"
        r"\f0\fs24 "
        r"\'cf\'f0\'e8\'e2\'e5\'f2, \'ec\'e8\'f0! \par "
        r"\u1045?\u1083?\u1082?\u1072? \par}"
    )
    path.write_text(rtf, encoding="ascii")
    return path


def make_docx_with_footnote(path: Path) -> Path:
    from docx import Document
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    doc = Document()
    p = doc.add_paragraph()
    p.add_run("Текст со сноской")
    ref = OxmlElement("w:footnoteReference")
    ref.set(qn("w:id"), "1")
    p.add_run()._r.append(ref)
    p.add_run(" и продолжение.")
    doc.save(str(path))

    with zipfile.ZipFile(path) as zf:
        entries = {name: zf.read(name) for name in zf.namelist()}
    rels_name = "word/_rels/document.xml.rels"
    rels = entries[rels_name].decode("utf-8")
    rels = rels.replace(
        "</Relationships>",
        '<Relationship Id="rIdFootnotesTest" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/footnotes" '
        'Target="footnotes.xml"/></Relationships>',
    )
    entries[rels_name] = rels.encode("utf-8")
    ct_name = "[Content_Types].xml"
    ct = entries[ct_name].decode("utf-8")
    ct = ct.replace(
        "</Types>",
        '<Override PartName="/word/footnotes.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.footnotes+xml"/></Types>',
    )
    entries[ct_name] = ct.encode("utf-8")
    entries["word/footnotes.xml"] = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:footnotes xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        '<w:footnote w:type="separator" w:id="-1"><w:p><w:r><w:separator/></w:r></w:p></w:footnote>'
        '<w:footnote w:id="1"><w:p><w:r><w:t>Текст сноски.</w:t></w:r></w:p></w:footnote>'
        "</w:footnotes>"
    ).encode("utf-8")
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
    return path
