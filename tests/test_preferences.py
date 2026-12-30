from __future__ import annotations

from brf_converter.preferences import load_settings, save_settings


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
