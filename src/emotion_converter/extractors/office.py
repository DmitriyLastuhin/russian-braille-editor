from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

from ..models import Block, Extraction
from .common import add_block, table_to_blocks


def _cell_value(value) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.strftime("%d.%m.%Y %H:%M").strip()
    if isinstance(value, date):
        return value.strftime("%d.%m.%Y")
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return " ".join(str(value).replace("\r", " ").replace("\n", " ").split())


def extract_xlsx(path: Path) -> Extraction:
    from openpyxl import load_workbook

    wb = load_workbook(filename=str(path), read_only=True, data_only=True)
    blocks: list[Block] = []
    warnings: list[str] = []
    try:
        for sheet in wb.worksheets:
            rows_all: list[list[str]] = []
            for row in sheet.iter_rows(values_only=True):
                cells = [_cell_value(v) for v in row]
                while cells and not cells[-1]:
                    cells.pop()
                rows_all.append(cells)
            while rows_all and not any(rows_all[-1]):
                rows_all.pop()
            while rows_all and not any(rows_all[0]):
                rows_all.pop(0)
            if not rows_all:
                continue
            add_block(blocks, "heading", f"Лист «{sheet.title}»", 1)
            first_len = sum(1 for c in rows_all[0] if c)
            header = first_len >= 2 and len(rows_all) > 1
            blocks.extend(table_to_blocks(rows_all, has_header=header, caption=""))
            if len(rows_all) > 2000:
                warnings.append(f"лист «{sheet.title}» очень большой: {len(rows_all)} строк")
    finally:
        wb.close()
    if not blocks:
        warnings.append("книга XLSX не содержит текста")
    return Extraction(blocks=blocks, warnings=warnings)


def extract_pptx(path: Path) -> Extraction:
    from pptx import Presentation

    prs = Presentation(str(path))
    blocks: list[Block] = []
    warnings: list[str] = []
    for n, slide in enumerate(prs.slides, 1):
        add_block(blocks, "heading", f"Слайд {n}", 1)
        title_shape = slide.shapes.title
        ordered_shapes = list(slide.shapes)
        ordered_shapes.sort(key=lambda s: ((s.top or 0), (s.left or 0)))
        title_done = False
        for shape in ordered_shapes:
            if title_shape is not None and shape == title_shape:
                title_done = True
                text = " ".join(shape.text.split()) if hasattr(shape, "text") else ""
                if text:
                    add_block(blocks, "heading", text, 2)
                continue
            if getattr(shape, "has_table", False) and shape.has_table:
                rows = [
                    [" ".join(cell.text.split()) for cell in row.cells]
                    for row in shape.table.rows
                ]
                blocks.extend(table_to_blocks(rows, has_header=True))
                continue
            if getattr(shape, "has_text_frame", False) and shape.has_text_frame:
                for paragraph in shape.text_frame.paragraphs:
                    text = " ".join(paragraph.text.split())
                    if not text:
                        continue
                    is_title_like = (
                        not title_done
                        and title_shape is None
                        and n == 1
                        and paragraph is shape.text_frame.paragraphs[0]
                    )
                    if is_title_like:
                        add_block(blocks, "heading", text, 2)
                        title_done = True
                    elif paragraph.level > 0 or _pptx_is_bullet(paragraph):
                        add_block(blocks, "list_item", "• " + text)
                    else:
                        add_block(blocks, "paragraph", text)
    if not blocks:
        warnings.append("презентация не содержит читаемого текста")
    return Extraction(blocks=blocks, warnings=warnings)


def _pptx_is_bullet(paragraph) -> bool:
    p_pr = paragraph._p.pPr
    if p_pr is None:
        return False
    return p_pr.find("{http://schemas.openxmlformats.org/drawingml/2006/main}buChar") is not None

