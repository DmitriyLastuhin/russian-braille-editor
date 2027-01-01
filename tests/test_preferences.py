from __future__ import annotations

import json
import os

from brf_converter import preferences
from brf_converter.branding import (
    APP_NAME,
    APP_NAME_EN,
    APP_PATH_NAME,
    APP_TAGLINE,
    APP_TAGLINE_EN,
)
from brf_converter.braille_transcode import SOURCE_CHOICES, TARGET_CHOICES
from brf_converter.cli import build_parser
from brf_converter.preferences import load_settings, save_settings


def test_new_program_names_and_explanations():
    assert APP_NAME == "Русский редактор Брайля"
    assert APP_NAME_EN == "Russian Braille Editor"
    assert APP_PATH_NAME == "Russian Braille Editor" and APP_PATH_NAME.isascii()


def test_generic_interface_does_not_tie_program_to_one_display():
    # Марка дисплея остаётся только у необязательного TXT для его переводчика.
    assert all("eMotion" not in label for _, label in SOURCE_CHOICES + TARGET_CHOICES)
    help_text = build_parser().format_help()
    assert "Преобразование документов в русский BRL" in help_text
    assert help_text.count("eMotion") == 1
    assert "--emotion-text" in help_text
    assert APP_TAGLINE == "Конвертер документов и редактор русского Брайля"
    assert APP_TAGLINE_EN == "Document converter and editor for Russian Braille"


def test_settings_round_trip(tmp_path):
    path = tmp_path / "settings.json"
    data = {"width": 32, "hyphenate": True, "output_dir": str(tmp_path / "out")}
    save_settings(data, path)
    assert load_settings(path) == data


def test_invalid_settings_are_ignored(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text("{not json", encoding="utf-8")
    assert load_settings(path) == {}
    path.write_text("[]", encoding="utf-8")
    assert load_settings(path) == {}


def test_renamed_settings_folder_reads_old_file_and_saves_new(tmp_path, monkeypatch):
    if os.name == "nt":
        monkeypatch.setenv("APPDATA", str(tmp_path))
    else:
        monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))

    old = preferences.legacy_settings_path()
    new = preferences.settings_path()
    assert old.parent.name == "BRF Converter"
    assert new.parent.name == "Russian Braille Editor"
    assert new.parent.name.isascii()

    old.parent.mkdir(parents=True)
    old_data = {"width": 32, "hyphenate": False, "output_dir": str(tmp_path / "out")}
    old.write_text(json.dumps(old_data, ensure_ascii=False), encoding="utf-8")

    # Перенос происходит сразу: новый файл создаётся, прежний уходит в резерв.
    assert load_settings() == old_data
    assert new.is_file()
    assert json.loads(new.read_text("utf-8")) == old_data
    backup = old.with_name(old.name + ".migrated-bak")
    assert backup.is_file() and not old.exists()
    assert json.loads(backup.read_text("utf-8")) == old_data

    new_data = {**old_data, "width": 36}
    save_settings(new_data)
    assert new.is_file()
    assert json.loads(new.read_text("utf-8")) == new_data
    assert load_settings() == new_data
    assert json.loads(backup.read_text("utf-8")) == old_data


def test_cyrillic_beta32_settings_are_migrated_before_older_ones(tmp_path, monkeypatch):
    if os.name == "nt":
        monkeypatch.setenv("APPDATA", str(tmp_path))
    else:
        monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))

    old = preferences.legacy_settings_path()
    interim = preferences.interim_settings_path()
    new = preferences.settings_path()
    assert interim.parent.name == "Русский редактор Брайля"
    assert new.parent.name == "Russian Braille Editor"

    old.parent.mkdir(parents=True)
    interim.parent.mkdir(parents=True)
    old.write_text('{"width": 25}', encoding="utf-8")
    interim_data = {
        "width": 37,
        "braille_format": "brf",
        "output_clean_text": True,
        "output_emotion_text": True,
        "output_settings_revision": 2,
        "output_dir": str(tmp_path / "Documents" / "Русский редактор Брайля"),
    }
    interim.write_text(json.dumps(interim_data), encoding="utf-8")

    # Кириллическая папка беты 32 новее старой папки BRF Converter.
    # Выбор BRF и TXT из старой версии не переносится: действуют новые значения.
    expected = {
        "width": 37,
        "output_dir": str(tmp_path / "Documents" / "Russian Braille Editor"),
    }
    assert load_settings() == expected
    assert json.loads(new.read_text("utf-8")) == expected
    interim_backup = interim.with_name(interim.name + ".migrated-bak")
    old_backup = old.with_name(old.name + ".migrated-bak")
    assert interim_backup.is_file() and not interim.exists()
    assert old_backup.is_file() and not old.exists()

    save_settings({"width": 38})
    assert json.loads(new.read_text("utf-8")) == {"width": 38}
    assert load_settings() == {"width": 38}
    # Содержимое прежних файлов целиком сохранено в резервных копиях.
    assert json.loads(interim_backup.read_text("utf-8")) == interim_data
    assert json.loads(old_backup.read_text("utf-8")) == {"width": 25}


def test_deleting_current_settings_returns_clean_defaults(tmp_path, monkeypatch):
    if os.name == "nt":
        monkeypatch.setenv("APPDATA", str(tmp_path))
    else:
        monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))

    old = preferences.legacy_settings_path()
    old.parent.mkdir(parents=True)
    old.write_text(
        json.dumps({
            "width": 34,
            "braille_format": "brf",
            "output_clean_text": True,
            "output_emotion_text": True,
            "output_settings_revision": 2,
        }),
        encoding="utf-8",
    )

    # Первый запуск переносит общие параметры, но не прежний выбор BRF/TXT.
    assert load_settings() == {"width": 34}
    new = preferences.settings_path()
    assert new.is_file()

    # Пользователь удаляет текущие настройки. Прежний файл уже переименован
    # в резервную копию и не должен возвращать формат BRF.
    new.unlink()
    assert load_settings() == {}
    assert not preferences.interim_settings_path().exists()
    assert not old.exists()
    assert old.with_name(old.name + ".migrated-bak").is_file()
