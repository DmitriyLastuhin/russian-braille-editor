from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from .branding import APP_NAME, LEGACY_APP_NAME


def _settings_base() -> Path:
    if os.name == "nt":
        base = os.environ.get("APPDATA")
        return Path(base) if base else Path.home() / "AppData" / "Roaming"
    base = os.environ.get("XDG_CONFIG_HOME")
    return Path(base) if base else Path.home() / ".config"


def settings_path() -> Path:
    """Return the per-user settings file (not next to the EXE)."""

    return _settings_base() / APP_NAME / "settings.json"


def legacy_settings_path() -> Path:
    """Прежний файл настроек BRF Converter: только источник для переноса."""

    return _settings_base() / LEGACY_APP_NAME / "settings.json"


def _read_settings(target: Path) -> dict[str, Any]:
    try:
        data = json.loads(target.read_text("utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def load_settings(path: Path | None = None) -> dict[str, Any]:
    if path is not None:
        return _read_settings(path)
    target = settings_path()
    if target.is_file():
        return _read_settings(target)
    # При первом запуске после переименования подхватываем прежние настройки.
    # Новый файл появится в папке с новым именем при первом сохранении.
    return _read_settings(legacy_settings_path())


def save_settings(data: dict[str, Any], path: Path | None = None) -> None:
    target = path or settings_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.with_name(target.name + ".tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    temp.replace(target)
