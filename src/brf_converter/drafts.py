from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime
from pathlib import Path

from .models import Block
from .preferences import settings_path


def drafts_dir() -> Path:
    """Directory for unpublished editor drafts."""

    return settings_path().parent / "drafts"


def _draft_path(source: Path, directory: Path | None = None) -> Path:
    resolved = source.expanduser().resolve()
    key = hashlib.sha256(
        os.path.normcase(str(resolved)).encode("utf-8")
    ).hexdigest()[:32]
    return (directory or drafts_dir()) / f"{key}.json"


def save_draft(
    source: Path,
    blocks: list[Block],
    warnings: list[str],
    directory: Path | None = None,
) -> Path:
    """Atomically save edited blocks until the next successful conversion."""

    source = source.expanduser().resolve()
    stat = source.stat()
    payload = {
        "version": 1,
        "source": str(source),
        "source_size": stat.st_size,
        "source_mtime_ns": stat.st_mtime_ns,
        "saved_at": datetime.now().isoformat(timespec="seconds"),
        "warnings": list(warnings),
        "blocks": [
            {
                "kind": block.kind,
                "text": block.text,
                "level": block.level,
                "emphasis": [list(item) for item in block.emphasis],
            }
            for block in blocks
        ],
    }
    target = _draft_path(source, directory)
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.with_name(target.name + ".tmp")
    temp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    temp.replace(target)
    return target


def load_draft(
    source: Path,
    directory: Path | None = None,
) -> tuple[list[Block], list[str]] | None:
    """Load an editor draft when it belongs to the current source version."""

    source = source.expanduser().resolve()
    target = _draft_path(source, directory)
    try:
        payload = json.loads(target.read_text("utf-8"))
        if not isinstance(payload, dict) or payload.get("version") != 1:
            return None
        if os.path.normcase(str(payload.get("source", ""))) != os.path.normcase(
            str(source)
        ):
            return None
        stat = source.stat()
        if (
            payload.get("source_size") != stat.st_size
            or payload.get("source_mtime_ns") != stat.st_mtime_ns
        ):
            return None
        raw_blocks = payload["blocks"]
        raw_warnings = payload.get("warnings", [])
        if not isinstance(raw_blocks, list) or not isinstance(raw_warnings, list):
            return None
        blocks: list[Block] = []
        for item in raw_blocks:
            if not isinstance(item, dict):
                return None
            kind = item.get("kind")
            text = item.get("text")
            level = item.get("level", 0)
            if not isinstance(kind, str) or not isinstance(text, str):
                return None
            if not isinstance(level, int):
                level = 0
            emphasis: list[tuple[int, int, str]] = []
            raw_emphasis = item.get("emphasis", [])
            if isinstance(raw_emphasis, list):
                for span in raw_emphasis:
                    if (
                        isinstance(span, list)
                        and len(span) == 3
                        and isinstance(span[0], int)
                        and isinstance(span[1], int)
                        and isinstance(span[2], str)
                    ):
                        emphasis.append((span[0], span[1], span[2]))
            blocks.append(Block(kind=kind, text=text, level=level, emphasis=emphasis))
        warnings = [item for item in raw_warnings if isinstance(item, str)]
        return blocks, warnings
    except (OSError, ValueError, KeyError, TypeError):
        return None


def remove_draft(source: Path, directory: Path | None = None) -> bool:
    """Remove an editor draft after success. Missing drafts are harmless."""

    try:
        _draft_path(source, directory).unlink(missing_ok=True)
        return True
    except OSError:
        return False
