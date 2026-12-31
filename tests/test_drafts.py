from __future__ import annotations

from brf_converter.drafts import load_draft, remove_draft, save_draft
from brf_converter.models import Block


def test_editor_draft_round_trip(tmp_path):
    source = tmp_path / "book.txt"
    source.write_text("Исходный текст.\n", encoding="utf-8")
    drafts = tmp_path / "drafts"
    blocks = [
        Block("heading", "Заголовок", 1),
        Block("paragraph", "Исправленный текст.", 0, [(0, 11, "italic")]),
    ]
    warnings = ["исходное предупреждение"]
    target = save_draft(source, blocks, warnings, directory=drafts)
    assert target.exists()
    assert load_draft(source, directory=drafts) == (blocks, warnings)
    assert remove_draft(source, directory=drafts)
    assert load_draft(source, directory=drafts) is None


def test_editor_draft_is_ignored_if_source_changed(tmp_path):
    source = tmp_path / "book.txt"
    source.write_text("Первый вариант.\n", encoding="utf-8")
    drafts = tmp_path / "drafts"
    save_draft(source, [Block("paragraph", "Исправлено.")], [], directory=drafts)
    source.write_text("Другой вариант исходника. Длиннее.\n", encoding="utf-8")
    assert load_draft(source, directory=drafts) is None


def test_editor_draft_ignores_corrupt_files(tmp_path):
    source = tmp_path / "book.txt"
    source.write_text("Текст.\n", encoding="utf-8")
    drafts = tmp_path / "drafts"
    target = save_draft(source, [Block("paragraph", "Исправлено.")], [], directory=drafts)
    target.write_text("{это не json", encoding="utf-8")
    assert load_draft(source, directory=drafts) is None
