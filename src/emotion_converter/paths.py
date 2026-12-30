from __future__ import annotations

import os
import sys
from pathlib import Path


def resource_root() -> Path:
    """Return the source tree root in development and the bundle root when frozen."""

    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS)  # type: ignore[attr-defined]
    return Path(__file__).resolve().parents[2]


def liblouis_root() -> Path:
    override = os.environ.get("EMOTION_CONVERTER_LIBLOUIS")
    if override:
        return Path(override)
    return resource_root() / "tools" / "liblouis"


def liblouis_bin() -> Path:
    return liblouis_root() / "bin" / "lou_translate.exe"


def liblouis_tables() -> Path:
    return liblouis_root() / "share" / "liblouis" / "tables"


def app_icon_path() -> Path:
    return resource_root() / "assets" / "app.ico"

