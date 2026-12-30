from __future__ import annotations

from pathlib import Path

from ..models import Block, Extraction
from .html import extract_html_string


def extract_legacy_office(path: Path) -> Extraction:
    """Read old binary Office files (DOC, XLS, PPT) without Microsoft Office.

    office-oxide converts the legacy format into an OOXML model in memory and
    can return a Markdown rendering.  We reuse the Markdown/HTML extractor so
    headings, lists and tables become the same blocks as for modern files.
    """

    try:
        import office_oxide
    except Exception as exc:  # pragma: no cover
        raise ValueError("для чтения старых форматов Office нужен пакет office-oxide") from exc

    doc = None
    try:
        doc = office_oxide.Document.open(str(path))
        if not any(
            ch.isalnum()
            for ch in (doc.plain_text() or "")
        ):
            return Extraction(warnings=["в старом файле Office не найден текст"])
        try:
            markdown = doc.to_markdown()
        except Exception:
            markdown = ""
        if markdown and markdown.strip():
            from markdown_it import MarkdownIt

            rendered = MarkdownIt("commonmark", {"html": True}).enable("table").render(markdown)
            extraction = extract_html_string(rendered)
            if extraction.blocks:
                return extraction
        text = doc.plain_text() or ""
    except Exception as exc:
        raise ValueError(f"не удалось прочитать файл {path.name}: {exc}") from exc
    finally:
        if doc is not None:
            try:
                doc.close()
            except Exception:
                pass

    blocks: list[Block] = []
    for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        clean = " ".join(line.split())
        if clean:
            blocks.append(Block(kind="paragraph", text=clean))
    if not blocks:
        return Extraction(warnings=[f"{path.name} не содержит текста"])
    return Extraction(blocks=blocks)

