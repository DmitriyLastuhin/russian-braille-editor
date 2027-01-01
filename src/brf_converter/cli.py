from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import __version__
from .braille_transcode import (
    ENCODING_BRF,
    ENCODING_CHTENIE,
    ENCODING_GOST,
    ENCODING_LOGOS,
    ENCODING_UNICODE,
    expand_inputs as expand_braille_inputs,
    transcode_many,
)
from .extractors.dispatch import SUPPORTED_EXTENSIONS, detect_format
from .folder_layout import output_subdir, unique_folder_label
from .models import ConversionError, ConversionOptions
from .pipeline import convert_many


def _configure_console() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except Exception:
            pass


def _expand_inputs(
    inputs: list[str],
    relative_dirs: dict[Path, Path] | None = None,
) -> list[Path]:
    result: list[Path] = []
    used_labels: set[str] = set()
    for raw in inputs:
        path = Path(raw).expanduser()
        if path.is_dir():
            root = path.resolve()
            label = unique_folder_label(root, used_labels)
            found = False
            for child in sorted(root.rglob("*")):
                if child.is_file():
                    try:
                        detect_format(child)
                    except Exception:
                        continue
                    result.append(child)
                    found = True
                    if relative_dirs is not None:
                        relative_dirs[child.resolve()] = output_subdir(
                            root, child, label
                        )
            if found:
                used_labels.add(label)
        else:
            result.append(path)
    return result


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="brf-convert",
        description=(
            "Преобразование документов в BRL для русского кода Braille eMotion "
            "и, при необходимости, в стандартный BRF."
        ),
    )
    p.add_argument("inputs", nargs="+", help="файлы или папки с документами")
    p.add_argument("-o", "--output-dir", help="папка для результатов")
    p.add_argument("--width", type=int, default=40, help="ширина строки BRF (по умолчанию 40)")
    p.add_argument(
        "--capital-mode",
        choices=["literary", "detailed"],
        default="literary",
        help="literary — без признака заглавных; detailed — с признаком заглавных",
    )
    p.add_argument(
        "--indent", type=int, default=1,
        help="абзацный отступ в ячейках (по ГОСТ Р 58511-2019 — 1; 2 — большой абзац)",
    )
    p.add_argument("--no-heading-separators", action="store_true")
    p.add_argument("--all-heading-separators", action="store_true")
    p.add_argument("--no-text", action="store_true", help="не сохранять очищенный TXT")
    p.add_argument(
        "--no-emotion-text", action="store_true",
        help="не сохранять TXT для встроенного переводчика eMotion",
    )
    p.add_argument(
        "--no-russian-brl", action="store_true",
        help=(
            "не создавать BRL для русского кода Braille eMotion "
            "(CP866, однобайтовые клетки)"
        ),
    )
    p.add_argument(
        "--brf", action="store_true",
        help=(
            "дополнительно сохранять стандартный BRF для кода US "
            "и других устройств"
        ),
    )
    p.add_argument("--overwrite", action="store_true")
    p.add_argument("--no-footnotes", action="store_true")
    p.add_argument("--no-emphasis", action="store_true",
                   help="не сохранять пометки курсива и жирного")
    p.add_argument("--no-inline-footnotes", action="store_true",
                   help="не вставлять сноски по месту ссылки (вынести в конец)")
    p.add_argument("--no-toc", action="store_true",
                   help="не добавлять оглавление из заголовков")
    p.add_argument("--no-page-numbers", action="store_true",
                   help="не разбивать BRF на пронумерованные страницы")
    p.add_argument("--lines-per-page", type=int, default=26,
                   help="строк на странице при постраничной нумерации (по умолчанию 26)")
    p.add_argument(
        "--no-hyphenation", action="store_true",
        help="не переносить слова по словарю (разрывать только по границе строки)",
    )
    p.add_argument(
        "--braille-source",
        choices=[
            ENCODING_UNICODE, ENCODING_BRF, ENCODING_GOST,
            ENCODING_LOGOS, ENCODING_CHTENIE,
        ],
        help=(
            "входные файлы — уже готовый Брайль: unicode (Braille Unicode) "
            "brf (Braille ASCII), gost (ГОСТ Р 58511-2019) "
            "logos (Logos, CP866) или chtenie («Чтение», CP866); "
            "документы при этом не разбираются"
        ),
    )
    p.add_argument(
        "--braille-target",
        choices=[
            ENCODING_UNICODE, ENCODING_BRF, ENCODING_GOST,
            ENCODING_LOGOS, ENCODING_CHTENIE,
        ],
        help=(
            "во что перекодировать готовый Брайль; по умолчанию: "
            "для Unicode — BRF, для BRF — Unicode, "
            "для ГОСТ, Logos и «Чтения» — BRF"
        ),
    )
    p.add_argument("--version", action="version", version="%(prog)s " + __version__)
    return p


def main(argv: list[str] | None = None) -> int:
    _configure_console()
    args = build_parser().parse_args(argv)
    if args.braille_source:
        return _run_braille_transcode(args)
    if args.braille_target:
        print(
            "Ошибка: --braille-target используется только вместе с --braille-source",
            file=sys.stderr,
        )
        return 2
    if args.no_russian_brl and not args.brf:
        print(
            "Ошибка: не выбран ни один формат Брайля. Уберите --no-russian-brl "
            "или добавьте --brf.",
            file=sys.stderr,
        )
        return 2
    if not 10 <= args.width <= 80:
        print("Ошибка: ширина должна быть от 10 до 80 ячеек", file=sys.stderr)
        return 2
    if not 0 <= args.indent <= 12:
        print("Ошибка: отступ должен быть от 0 до 12 ячеек", file=sys.stderr)
        return 2
    if not 3 <= args.lines_per_page <= 200:
        print("Ошибка: число строк на странице должно быть от 3 до 200", file=sys.stderr)
        return 2
    relative_dirs: dict[Path, Path] = {}
    paths = _expand_inputs(args.inputs, relative_dirs)
    if not paths:
        print("Не найдено входных файлов.", file=sys.stderr)
        return 2
    opts = ConversionOptions(
        width=args.width,
        capital_mode=args.capital_mode,
        paragraph_indent=args.indent,
        heading_separators=not args.no_heading_separators,
        top_level_only_separators=not args.all_heading_separators,
        output_brf=args.brf,
        output_clean_text=not args.no_text,
        output_emotion_text=not args.no_emotion_text,
        output_russian_brl=not args.no_russian_brl,
        include_footnotes=not args.no_footnotes,
        emphasis=not args.no_emphasis,
        inline_footnotes=not args.no_inline_footnotes,
        table_of_contents=not args.no_toc,
        page_numbers=not args.no_page_numbers,
        lines_per_page=args.lines_per_page,
        hyphenate=not args.no_hyphenation,
        overwrite=args.overwrite,
    )

    def progress(index: int, total: int, result) -> None:
        prefix = f"[{index}/{total}]"
        if result.ok:
            primary = (
                result.russian_brl_path
                or result.brf_path
                or result.text_path
                or result.emotion_path
            )
            print(f"{prefix} OK: {result.input_path.name} -> {primary}")
            if result.brf_path and result.russian_brl_path:
                print(f"    стандартный BRF: {result.brf_path}")
            if result.emotion_path:
                print(f"    для eMotion: {result.emotion_path}")
            if result.text_path:
                print(f"    обычный TXT: {result.text_path}")
            for warning in result.warnings:
                print(f"    предупреждение: {warning}")
        else:
            print(f"{prefix} ОШИБКА: {result.input_path.name}: {result.message}", file=sys.stderr)

    results = convert_many(
        paths,
        args.output_dir,
        options=opts,
        progress=progress,
        relative_dirs=relative_dirs or None,
    )
    failed = sum(1 for result in results if not result.ok)
    print(f"\nГотово: {len(results) - failed} из {len(results)}; ошибок: {failed}.")
    return 0 if failed == 0 else 1


def _run_braille_transcode(args) -> int:
    """Перекодировать готовые брайлевские файлы, не трогая обычную вёрстку."""

    source = args.braille_source
    target = args.braille_target
    if not target:
        target = ENCODING_UNICODE if source == ENCODING_BRF else ENCODING_BRF
    if target == source:
        print(
            "Ошибка: исходная и выходная кодировки совпадают — выберите другую",
            file=sys.stderr,
        )
        return 2
    paths = expand_braille_inputs(args.inputs)
    if not paths:
        print("Не найдено входных файлов.", file=sys.stderr)
        return 2

    def progress(index: int, total: int, result) -> None:
        prefix = f"[{index}/{total}]"
        if result.ok:
            print(f"{prefix} OK: {result.input_path.name} -> {result.output_path}")
            for warning in result.warnings:
                print(f"    предупреждение: {warning}")
        else:
            print(
                f"{prefix} ОШИБКА: {result.input_path.name}: {result.message}",
                file=sys.stderr,
            )

    results = transcode_many(
        paths,
        args.output_dir,
        source=source,
        target=target,
        overwrite=args.overwrite,
        progress=progress,
    )
    failed = sum(1 for result in results if not result.ok)
    print(f"\nГотово: {len(results) - failed} из {len(results)}; ошибок: {failed}.")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
