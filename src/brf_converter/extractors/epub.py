from __future__ import annotations

import zipfile
from pathlib import Path

from ..models import Block, Extraction
from .html import extract_html_string


def extract_epub(path: Path) -> Extraction:
    with zipfile.ZipFile(path) as zf:
        names = set(zf.namelist())
        if "META-INF/encryption.xml" in names:
            enc = zf.read("META-INF/encryption.xml").decode("utf-8", "ignore")
            if "EncryptionMethod" in enc or "encrypted" in enc.lower():
                raise ValueError("EPUB защищён DRM или зашифрован")

    try:
        from ebooklib import ITEM_DOCUMENT, epub

        book = epub.read_epub(str(path))
        blocks: list[Block] = []
        warnings: list[str] = []
        seen_ids: set[str] = set()
        for spine_entry in book.spine:
            if isinstance(spine_entry, tuple):
                idref, linear = spine_entry[0], spine_entry[1] if len(spine_entry) > 1 else "yes"
                if str(linear).lower() == "no":
                    continue
            else:
                idref = spine_entry
            if idref in seen_ids:
                continue
            seen_ids.add(idref)
            item = book.get_item_with_id(idref)
            if item is None or item.get_type() != ITEM_DOCUMENT:
                continue
            name = (item.get_name() or "").lower()
            props = getattr(item, "properties", []) or []
            if (
                name.endswith(".ncx")
                or "nav" in props
                or name.endswith(("nav.xhtml", "nav.html", "toc.xhtml"))
            ):
                # Navigation documents duplicate the TOC; they are not content.
                continue
            content = item.get_content()
            if isinstance(content, bytes):
                html = content.decode("utf-8", "replace")
            else:
                html = str(content)
            result = extract_html_string(html, source_name=name)
            blocks.extend(result.blocks)
            warnings.extend(result.warnings)
        if not blocks:
            warnings.append("EPUB не содержит читаемого текста")
        return Extraction(blocks=blocks, warnings=warnings)
    except Exception as exc:
        raise ValueError(f"не удалось прочитать EPUB: {exc}") from exc
