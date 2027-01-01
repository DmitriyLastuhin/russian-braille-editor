from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path


@dataclass(slots=True)
class Block:
    """One logical block of text."""

    kind: str = "paragraph"
    text: str = ""
    level: int = 0
    emphasis: list[tuple[int, int, str]] = field(default_factory=list)


@dataclass(slots=True)
class Extraction:
    """Result of reading one input document."""

    blocks: list[Block] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


@dataclass(slots=True)
class ConversionOptions:
    width: int = 40
    capital_mode: str = "literary"  # "literary" or "detailed"
    paragraph_indent: int = 1  # ГОСТ Р 58511-2019: обычный абзац — одна клетка
    heading_separators: bool = True
    top_level_only_separators: bool = True
    output_brf: bool = True  # библиотека по умолчанию сохраняет оба формата; GUI и CLI — только BRL
    output_clean_text: bool = True
    output_emotion_text: bool = True
    output_russian_brl: bool = True
    include_footnotes: bool = True
    hyphenate: bool = True
    emphasis: bool = True
    inline_footnotes: bool = True
    table_of_contents: bool = True
    page_numbers: bool = True
    lines_per_page: int = 26
    overwrite: bool = False


@dataclass(slots=True)
class ConversionResult:
    input_path: Path
    ok: bool
    brf_path: Path | None = None
    russian_brl_path: Path | None = None
    text_path: Path | None = None
    emotion_path: Path | None = None
    message: str = ""
    warnings: list[str] = field(default_factory=list)
    block_count: int = 0
    line_count: int = 0
    output_bytes: int = 0


class ConversionError(Exception):
    """A user-facing conversion error."""


class UnsupportedFormatError(ConversionError):
    """The input format is not supported by this build."""
