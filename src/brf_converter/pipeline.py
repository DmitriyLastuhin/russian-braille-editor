from __future__ import annotations

import threading
import re
from dataclasses import replace
from pathlib import Path

from .braille import BrailleEngineError, translate_lines
from .book import append_table_of_contents, paginate_lines
from .emphasis import decorate_spans, decorate_with_braille_markers, parse_marked
from .extractors.dispatch import extract_document
from .hyphenation import hyphen_positions
from .layout import render_brf, render_clean_text, render_emotion_text
from .models import (
    BRAILLE_BRF,
    BRAILLE_FORMATS,
    BRAILLE_RUSSIAN_BRL,
    Block,
    ConversionError,
    ConversionOptions,
    ConversionResult,
)
from .normalize import normalize_inline
from .russian_brl import (
    RUSSIAN_BRL_SUFFIX,
    encode_russian_brl,
    validate_russian_brl,
)
from .validator import validate_brf, validate_clean_text, validate_emotion_text


_KINDS = {
    "paragraph", "heading", "list_item", "quote", "verse", "footnote",
    "table_row",
}


def _normalize_blocks(blocks: list[Block], warnings: list[str]) -> list[Block]:
    result: list[Block] = []
    for block in blocks:
        source = decorate_spans(block.text, block.emphasis) if block.emphasis else block.text
        text, w = normalize_inline(source)
        text, spans = parse_marked(text)
        warnings.extend(w)
        if not text:
            continue
        kind = block.kind if block.kind in _KINDS else "paragraph"
        level = block.level if kind == "heading" else block.level
        if kind == "heading":
            level = max(1, min(6, level or 1))
        result.append(Block(kind=kind, text=text, level=level, emphasis=spans))
    return result


def _without_footnotes(blocks: list[Block]) -> list[Block]:
    had_footnotes = any(block.kind == "footnote" for block in blocks)
    if not had_footnotes:
        return list(blocks)
    result: list[Block] = []
    for i, block in enumerate(blocks):
        if block.kind == "footnote":
            continue
        if had_footnotes and block.kind == "heading" and block.text.strip().casefold() in {
            "примечания", "сноски", "комментарии",
        }:
            # Remove generated notes headings only when there are no remaining
            # footnote blocks after them.
            if not any(b.kind == "footnote" for b in blocks[i:]):
                continue
        if block.text.strip():
            result.append(block)
    return result


def _candidate_paths(
    input_path: Path, output_dir: Path
) -> tuple[Path, Path, Path, Path]:
    stem = input_path.stem
    return (
        output_dir / f"{stem}-braille.brf",
        output_dir / f"{stem}{RUSSIAN_BRL_SUFFIX}",
        output_dir / f"{stem}-text.txt",
        output_dir / f"{stem}-emotion.txt",
    )


def _unique_paths(
    input_path: Path, output_dir: Path
) -> tuple[Path, Path, Path, Path]:
    brf, russian, txt, emotion = _candidate_paths(input_path, output_dir)
    if not brf.exists() and not russian.exists() and not txt.exists() and not emotion.exists():
        return brf, russian, txt, emotion
    for n in range(2, 10000):
        b = brf.with_name(f"{brf.stem} ({n}){brf.suffix}")
        r = russian.with_name(f"{russian.stem} ({n}){russian.suffix}")
        t = txt.with_name(f"{txt.stem} ({n}){txt.suffix}")
        e = emotion.with_name(f"{emotion.stem} ({n}){emotion.suffix}")
        if not b.exists() and not r.exists() and not t.exists() and not e.exists():
            return b, r, t, e
    raise ConversionError("не удалось подобрать свободное имя для результата")


def _write_atomic(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(data)
    tmp.replace(path)


def prepare_blocks(
    input_path: str | Path,
    options: ConversionOptions | None = None,
) -> tuple[list[Block], list[str]]:
    """Extract and normalize text for editing or for a normal conversion."""

    opts = options or ConversionOptions()
    src = Path(input_path).expanduser().resolve()
    if not src.is_file():
        raise ConversionError(f"файл не найден: {src}")
    try:
        extraction = extract_document(
            src,
            inline_footnotes=opts.inline_footnotes and opts.include_footnotes,
            include_note_references=opts.include_footnotes,
        )
    except ConversionError:
        raise
    except ValueError as exc:
        raise ConversionError(str(exc)) from exc
    except Exception as exc:
        raise ConversionError(f"ошибка чтения {src.name}: {exc}") from exc

    warnings = list(extraction.warnings)
    blocks = _normalize_blocks(extraction.blocks, warnings)
    if not opts.include_footnotes:
        blocks = _without_footnotes(blocks)
    if not blocks:
        raise ConversionError("в документе не найден текст для преобразования")
    return blocks, warnings


def convert_file(
    input_path: str | Path,
    output_dir: str | Path | None = None,
    *,
    options: ConversionOptions | None = None,
    prepared_blocks: list[Block] | None = None,
    prepared_warnings: list[str] | None = None,
) -> ConversionResult:
    """Convert one document and return a result.

    All original files are opened read-only.  Errors are reported through
    ConversionError to the CLI/GUI layer.
    """

    opts = options or ConversionOptions()
    if opts.braille_format not in BRAILLE_FORMATS:
        raise ConversionError(
            f"неизвестный основной формат Брайля: {opts.braille_format!r}; "
            f"допустимы {BRAILLE_RUSSIAN_BRL!r} и {BRAILLE_BRF!r}"
        )
    # Проверяем параметры до чтения документа: иначе недопустимое сочетание
    # «ширина 10 — отступ 10» из полей GUI/CLI обрывало преобразование
    # внутренним ValueError из вёрстки вместо понятного сообщения.
    if opts.width < 8:
        raise ConversionError("ширина строки должна быть не меньше 8 ячеек")
    if not 0 <= opts.paragraph_indent < opts.width:
        raise ConversionError(
            f"абзацный отступ ({opts.paragraph_indent}) должен быть меньше "
            f"ширины строки ({opts.width})"
        )
    if not 3 <= opts.lines_per_page <= 200:
        raise ConversionError("число строк на странице должно быть от 3 до 200")
    src = Path(input_path).expanduser().resolve()
    if not src.is_file():
        raise ConversionError(f"файл не найден: {src}")
    out_dir = Path(output_dir).expanduser().resolve() if output_dir else src.parent / "brf-output"
    out_dir.mkdir(parents=True, exist_ok=True)

    if prepared_blocks is None:
        blocks, warnings = prepare_blocks(src, opts)
    else:
        warnings = list(prepared_warnings or [])
        blocks = _normalize_blocks(prepared_blocks, warnings)
        if not blocks:
            raise ConversionError("в исправленном документе не осталось текста")

    translation_sources = [
        decorate_with_braille_markers(block.text, block.emphasis)
        if opts.emphasis and block.emphasis
        else block.text
        for block in blocks
    ]
    try:
        translated, messages = translate_lines(
            translation_sources, capital_mode=opts.capital_mode
        )
    except (BrailleEngineError, ValueError) as exc:
        raise ConversionError(str(exc)) from exc
    warnings.extend(messages)

    hyphen_lines = None
    if opts.hyphenate:
        hyphen_lines, hyphen_messages = hyphen_positions(
            translation_sources,
            translated,
            capital_mode=opts.capital_mode,
        )
        warnings.extend(hyphen_messages)
    heading_positions: list[tuple[int, int]] = []
    lines = render_brf(
        blocks,
        translated,
        opts,
        hyphen_lines,
        heading_positions=heading_positions,
    )
    if not lines:
        raise ConversionError("после вёрстки не осталось строк")
    if opts.table_of_contents:
        lines, toc_warnings = append_table_of_contents(
            lines, blocks, translated, heading_positions, opts
        )
        warnings.extend(toc_warnings)

    final_line_count = len(lines)
    if opts.page_numbers:
        content, page_warnings = paginate_lines(
            lines,
            width=opts.width,
            lines_per_page=opts.lines_per_page,
            capital_mode=opts.capital_mode,
        )
        warnings.extend(page_warnings)
        final_line_count = content.count("\r\n")
    else:
        content = "\r\n".join(lines) + "\r\n"
    problems = validate_brf(
        content, width=opts.width, allow_form_feed=opts.page_numbers
    )
    if problems:
        raise ConversionError("BRF не прошёл проверку: " + "; ".join(problems))

    if opts.overwrite:
        brf_path, russian_brl_path, text_path, emotion_path = _candidate_paths(src, out_dir)
    else:
        brf_path, russian_brl_path, text_path, emotion_path = _unique_paths(src, out_dir)

    brf_bytes = content.encode("ascii")
    write_brf = opts.braille_format == BRAILLE_BRF
    write_russian_brl = opts.braille_format == BRAILLE_RUSSIAN_BRL
    if write_brf:
        _write_atomic(brf_path, brf_bytes)
    result = ConversionResult(
        input_path=src,
        ok=True,
        brf_path=brf_path if write_brf else None,
        warnings=_dedupe(warnings),
        block_count=len(blocks),
        line_count=final_line_count,
        output_bytes=len(brf_bytes),
    )

    if write_russian_brl:
        russian_brl = encode_russian_brl(content)
        russian_problems = validate_russian_brl(
            russian_brl, width=opts.width, allow_form_feed=opts.page_numbers
        )
        if russian_problems:
            raise ConversionError(
                "BRL для русского кода не прошёл проверку: "
                + "; ".join(russian_problems)
            )
        _write_atomic(russian_brl_path, russian_brl)
        result.russian_brl_path = russian_brl_path

    if opts.output_clean_text:
        clean = render_clean_text(blocks)
        if validate_clean_text(clean):
            warnings.extend(validate_clean_text(clean))
        else:
            _write_atomic(text_path, clean.encode("utf-8-sig"))
            result.text_path = text_path

    if opts.output_emotion_text:
        emotion = render_emotion_text(blocks, opts)
        emotion_problems = validate_emotion_text(emotion)
        if emotion_problems:
            warnings.extend(emotion_problems)
        else:
            _write_atomic(emotion_path, emotion.encode("utf-8"))
            result.emotion_path = emotion_path

    result.warnings = _dedupe(warnings)
    result.message = f"готово: {final_line_count} строк Брайля, {len(blocks)} блоков"
    if result.warnings:
        result.message += f", предупреждений: {len(result.warnings)}"
    return result


def _dedupe(items: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for item in items:
        if item and item not in seen:
            seen.add(item)
            result.append(item)
    return result


def convert_many(
    paths: list[str | Path],
    output_dir: str | Path | None = None,
    *,
    options: ConversionOptions | None = None,
    cancel_event: threading.Event | None = None,
    progress=None,
    prepared_blocks: dict[Path, tuple[list[Block], list[str]]] | None = None,
    relative_dirs: dict[Path, Path] | None = None,
) -> list[ConversionResult]:
    results: list[ConversionResult] = []
    base_output = Path(output_dir).expanduser().resolve() if output_dir is not None else None
    for index, path in enumerate(paths, 1):
        if cancel_event is not None and cancel_event.is_set():
            break
        try:
            resolved = Path(path).expanduser().resolve()
            prepared = None
            if prepared_blocks is not None:
                prepared = prepared_blocks.get(resolved)
            item_output = output_dir
            if relative_dirs is not None and base_output is not None:
                relative = relative_dirs.get(resolved)
                if relative is not None:
                    relative = Path(relative)
                    if relative.is_absolute() or ".." in relative.parts:
                        raise ConversionError(
                            "недопустимый относительный путь папки результата"
                        )
                    item_output = base_output / relative
            if prepared is None:
                result = convert_file(path, item_output, options=options)
            else:
                prepared_list, prepared_warnings = prepared
                result = convert_file(
                    path,
                    item_output,
                    options=options,
                    prepared_blocks=prepared_list,
                    prepared_warnings=prepared_warnings,
                )
        except ConversionError as exc:
            result = ConversionResult(input_path=Path(path), ok=False, message=str(exc))
        results.append(result)
        if progress is not None:
            progress(index, len(paths), result)
    return results
