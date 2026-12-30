from __future__ import annotations

from pathlib import Path

from ..models import Block, Extraction
from .common import add_block, normalize_bullet
from .text import decode_bytes


def extract_rtf(path: Path) -> Extraction:
    from striprtf.striprtf import rtf_to_text

    data = path.read_bytes()
    raw = data.decode("latin-1", "replace")
    # Try the common Russian RTF code page first, then the Western default.
    text = None
    last_error: Exception | None = None
    for enc in ("cp1251", "cp1252", "utf-8"):
        try:
            candidate = rtf_to_text(raw, encoding=enc, errors="replace")
            if candidate and ("Р" in candidate or "С" in candidate or enc == "cp1252"):
                text = candidate
                if enc == "cp1251" or any("А" <= ch <= "я" for ch in candidate):
                    break
        except Exception as exc:  # pragma: no cover - parser-specific
            last_error = exc
    if text is None:
        raise ValueError(f"не удалось прочитать RTF: {last_error}")

    text = text.replace("\r\n", "\n").replace("\r", "\n")
    blocks: list[Block] = []
    for line in text.split("\n"):
        clean = " ".join(line.split())
        if clean:
            add_block(blocks, "paragraph", normalize_bullet(clean))
    return Extraction(blocks=blocks, warnings=[])
