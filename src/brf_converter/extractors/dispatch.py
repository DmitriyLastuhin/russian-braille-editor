from __future__ import annotations

import zipfile
from pathlib import Path

from ..models import Extraction, UnsupportedFormatError


SUPPORTED_EXTENSIONS = {
    ".txt", ".text", ".log", ".json",
    ".md", ".markdown",
    ".html", ".htm", ".xhtml",
    ".docx", ".docm",
    ".pdf",
    ".epub",
    ".fb2",
    ".rtf",
    ".odt",
    ".xlsx", ".xlsm",
    ".pptx",
    ".doc", ".xls", ".ppt",
}


def _sniff_zip(path: Path) -> str | None:
    try:
        with zipfile.ZipFile(path) as zf:
            names = set(zf.namelist())
    except (zipfile.BadZipFile, OSError):
        return None
    if "mimetype" in names:
        try:
            with zipfile.ZipFile(path) as zf:
                mimetype = zf.read("mimetype").decode("ascii", "ignore").strip()
        except Exception:
            mimetype = ""
        if mimetype == "application/epub+zip":
            return "epub"
        if "content.xml" in names:
            return "odt"
    if "word/document.xml" in names:
        return "docx"
    if "xl/workbook.xml" in names:
        return "xlsx"
    if "ppt/presentation.xml" in names:
        return "pptx"
    if any(name.lower().endswith(".fb2") for name in names):
        return "fb2zip"
    return None


def detect_format(path: Path) -> str:
    ext = path.suffix.lower()
    if ext in {".md", ".markdown"}:
        return "markdown"
    if ext in {".html", ".htm", ".xhtml"}:
        return "html"
    if ext in {".docx", ".docm"}:
        return "docx"
    if ext == ".pdf":
        return "pdf"
    if ext == ".epub":
        return "epub"
    if ext == ".fb2":
        return "fb2"
    if ext == ".rtf":
        return "rtf"
    if ext == ".odt":
        return "odt"
    if ext in {".xlsx", ".xlsm"}:
        return "xlsx"
    if ext == ".pptx":
        return "pptx"
    if ext == ".doc":
        return "legacy_office"
    if ext in {".xls", ".ppt"}:
        return "legacy_office"
    if ext in {".txt", ".text", ".log", ".json"}:
        return "text"

    # Content sniffing for files without a useful extension.
    try:
        with path.open("rb") as fh:
            head = fh.read(512)
    except OSError:
        head = b""
    if head.startswith(b"%PDF-"):
        return "pdf"
    if head.startswith(b"{\\rtf"):
        return "rtf"
    if head.lstrip().startswith(b"PK"):
        kind = _sniff_zip(path)
        if kind:
            return kind
    lower = head.lstrip().lower()
    if b"<fictionbook" in lower:
        return "fb2"
    raise UnsupportedFormatError(
        f"формат файла «{path.suffix or 'без расширения'}» не поддерживается"
    )


def _extract_fb2_zip(path: Path) -> Extraction:
    import tempfile

    with zipfile.ZipFile(path) as zf:
        names = [n for n in zf.namelist() if n.lower().endswith(".fb2")]
        if not names:
            raise UnsupportedFormatError("в ZIP не найден файл FB2")
        with tempfile.TemporaryDirectory(prefix="emotion-fb2-") as tmp:
            target = Path(tmp) / "book.fb2"
            target.write_bytes(zf.read(names[0]))
            from .fb2 import extract_fb2

            return extract_fb2(target)


def extract_document(
    path: Path,
    *,
    inline_footnotes: bool = False,
    include_note_references: bool = True,
) -> Extraction:
    kind = detect_format(path)
    if kind == "text":
        from .text import extract_plain_text

        return extract_plain_text(path)
    if kind == "markdown":
        from .text import extract_markdown

        return extract_markdown(path)
    if kind == "html":
        from .html import extract_html

        return extract_html(path)
    if kind == "docx":
        from .docx import extract_docx

        return extract_docx(path, inline_footnotes=inline_footnotes)
    if kind == "pdf":
        from .pdf import extract_pdf

        return extract_pdf(path)
    if kind == "epub":
        from .epub import extract_epub

        return extract_epub(path)
    if kind == "fb2":
        from .fb2 import extract_fb2

        return extract_fb2(path)
    if kind == "fb2zip":
        return _extract_fb2_zip(path)
    if kind == "rtf":
        from .rtf import extract_rtf

        return extract_rtf(path)
    if kind == "odt":
        from .odt import extract_odt

        return extract_odt(
            path,
            inline_footnotes=inline_footnotes,
            include_note_references=include_note_references,
        )
    if kind == "xlsx":
        from .office import extract_xlsx

        return extract_xlsx(path)
    if kind == "pptx":
        from .office import extract_pptx

        return extract_pptx(path)
    if kind == "legacy_office":
        from .legacy_office import extract_legacy_office

        return extract_legacy_office(path)
    raise UnsupportedFormatError(f"формат «{kind}» пока не поддерживается")
