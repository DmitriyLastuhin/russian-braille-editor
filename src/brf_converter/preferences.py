from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from .branding import APP_PATH_NAME, INTERIM_PATH_NAME, LEGACY_APP_NAME


_OUTPUT_SETTING_KEYS = (
    "braille_format",
    "output_clean_text",
    "output_emotion_text",
    "output_settings_revision",
    "output_russian_brl",
    "output_brf",
)


def _settings_base() -> Path:
    if os.name == "nt":
        base = os.environ.get("APPDATA")
        return Path(base) if base else Path.home() / "AppData" / "Roaming"
    base = os.environ.get("XDG_CONFIG_HOME")
    return Path(base) if base else Path.home() / ".config"


def settings_path() -> Path:
    """Return the per-user settings file (not next to the EXE)."""

    return _settings_base() / APP_PATH_NAME / "settings.json"


def interim_settings_path() -> Path:
    """Папка бета-версии 32 с кириллицей: источник для переноса настроек."""

    return _settings_base() / INTERIM_PATH_NAME / "settings.json"


def legacy_settings_path() -> Path:
    """Прежний файл настроек BRF Converter: только источник для переноса."""

    return _settings_base() / LEGACY_APP_NAME / "settings.json"


def _read_settings(target: Path) -> dict[str, Any]:
    try:
        data = json.loads(target.read_text("utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _write_settings(target: Path, data: dict[str, Any]) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.with_name(target.name + ".tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    temp.replace(target)


def _retire_settings_file(path: Path) -> None:
    """Переименовать прежний settings.json, чтобы он не воскресал после удаления новых."""

    if not path.is_file():
        return
    backup = path.with_name(path.name + ".migrated-bak")
    number = 2
    while backup.exists():
        backup = path.with_name(f"{path.name}.migrated-bak{number}")
        number += 1
    try:
        path.replace(backup)
    except OSError:
        # Если переименовать не удалось, настройки форматов из старого файла
        # всё равно не загрузятся: их отбрасывает _legacy_settings().
        pass


def _retire_legacy_files() -> None:
    for previous in (interim_settings_path(), legacy_settings_path()):
        _retire_settings_file(previous)


def _legacy_settings(path: Path) -> dict[str, Any]:
    """Прочитать только общие параметры прежней версии.

    Выбор формата Брайля и дополнительные TXT не переносим: после
    переименования и смены правил это снова значения по умолчанию — русский
    BRL и оба TXT сняты. Иначе удалённые пользователем настройки могли бы
    «воскреснуть» из старой папки вместе с прежним выбором BRF.
    """

    data = _read_settings(path)
    for key in _OUTPUT_SETTING_KEYS:
        data.pop(key, None)
    output_dir = data.get("output_dir")
    if isinstance(output_dir, str) and output_dir.strip():
        folder = Path(output_dir)
        if (
            folder.name in (INTERIM_PATH_NAME, LEGACY_APP_NAME)
            and folder.parent.name.casefold() == "documents"
        ):
            data["output_dir"] = str(folder.parent / APP_PATH_NAME)
    return data


def load_settings(path: Path | None = None) -> dict[str, Any]:
    if path is not None:
        return _read_settings(path)
    target = settings_path()
    if target.is_file():
        # Если латинские настройки уже есть, оставшиеся файлы прежних версий
        # больше не нужны как источник. Переименовываем их в резервные, чтобы
        # удаление текущих настроек действительно давало чистые значения.
        _retire_legacy_files()
        return _read_settings(target)
    # При первом запуске после переименования переносим общие параметры из
    # промежуточной кириллической папки беты 32 или из старой папки
    # BRF Converter. Перенос происходит сразу, а прежние файлы переименовываются
    # в .migrated-bak: просто так из них настройки больше не воскресают.
    for previous in (interim_settings_path(), legacy_settings_path()):
        if previous.is_file():
            data = _legacy_settings(previous)
            try:
                _write_settings(target, data)
            except OSError:
                return data
            _retire_legacy_files()
            return data
    return {}


def save_settings(data: dict[str, Any], path: Path | None = None) -> None:
    target = path or settings_path()
    _write_settings(target, data)
    if path is None:
        _retire_legacy_files()
