from __future__ import annotations

import json
import os

from brf_converter import preferences
from brf_converter.branding import (
    APP_NAME,
    APP_NAME_EN,
    APP_TAGLINE,
    APP_TAGLINE_EN,
)
from brf_converter.preferences import load_settings, save_settings


def test_new_program_names_and_explanations():
    assert APP_NAME == "Русский редактор Брайля"
    assert APP_NAME_EN == "Russian Braille Editor"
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
    assert new.parent.name == "Русский редактор Брайля"

    old.parent.mkdir(parents=True)
    old_data = {"width": 32, "hyphenate": False, "output_dir": str(tmp_path / "out")}
    old.write_text(json.dumps(old_data, ensure_ascii=False), encoding="utf-8")

    # До первого сохранения читаем прежние настройки, но новый путь ещё пуст.
    assert load_settings() == old_data
    assert not new.exists()

    new_data = {**old_data, "width": 36}
    save_settings(new_data)
    assert new.is_file()
    assert json.loads(new.read_text("utf-8")) == new_data
    assert load_settings() == new_data
    # Старый файл остаётся нетронутым резервным источником.
    assert json.loads(old.read_text("utf-8")) == old_data
