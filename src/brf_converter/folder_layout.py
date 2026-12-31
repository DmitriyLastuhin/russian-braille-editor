from __future__ import annotations

from pathlib import Path


def unique_folder_label(root: Path, used: set[str]) -> str:
    """Choose a non-conflicting top-level folder name for one source root."""

    base = root.name.strip().rstrip(" .") or root.drive.rstrip(":\\/").replace(":", "") or "Папка"
    label = base
    number = 2
    while label.casefold() in {item.casefold() for item in used}:
        label = f"{base} ({number})"
        number += 1
    return label


def output_subdir(root: Path, source: Path, label: str) -> Path:
    """Relative output folder for a file found under the selected root."""

    relative_parent = source.parent.relative_to(root)
    return Path(label) / relative_parent
