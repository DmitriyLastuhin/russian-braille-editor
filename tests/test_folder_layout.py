from __future__ import annotations

from pathlib import Path

from brf_converter.folder_layout import output_subdir, unique_folder_label


def test_unique_folder_label_adds_suffix_for_same_names():
    used: set[str] = set()
    first = unique_folder_label(Path(r"D:\A\Книги"), used)
    used.add(first)
    second = unique_folder_label(Path(r"D:\B\Книги"), used)
    assert first == "Книги"
    assert second == "Книги (2)"


def test_output_subdir_keeps_nested_relative_path():
    root = Path(r"D:\Книги")
    source = root / "Роман" / "Глава 1" / "Том 1.docx"
    assert output_subdir(root, source, "Книги") == Path("Книги") / "Роман" / "Глава 1"


def test_output_subdir_for_file_in_root_is_root_name():
    root = Path(r"D:\Книги")
    source = root / "Том 1.docx"
    assert output_subdir(root, source, "Книги") == Path("Книги")
