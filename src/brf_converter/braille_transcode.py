"""Перекодировка готовых брайлевских файлов.

Обычный путь конвертора читает печатный документ и сам расставляет Брайль.
Здесь наоборот: файл уже состоит из брайлевских клеток, и его нужно перевести
из одной кодировки в другую.  Сейчас поддержаны Braille Unicode, стандартный
BRF (Braille ASCII, США), ГОСТ Р 58511-2019, Logos и «Чтение» (российский
Брайль, CP866).
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from .gost_table import GOST_TABLE
from .logos_table import LOGOS_TABLE
from .chtenie_table import CHTENIE_TABLE
from .models import ConversionError
from .paths import liblouis_tables


class BrailleTranscodeError(ConversionError):
    """Понятная пользователю ошибка перекодировки готового Брайля."""


ENCODING_UNICODE = "unicode"
ENCODING_BRF = "brf"
ENCODING_GOST = "gost"
ENCODING_LOGOS = "logos"
ENCODING_CHTENIE = "chtenie"

_GOST_LABEL = "ГОСТ Р 58511-2019 (Россия, 6 точек)"
_LOGOS_LABEL = "Logos (Россия, 6 точек)"
_CHTENIE_LABEL = "«Чтение» (Россия, 6 точек)"

SOURCE_CHOICES: tuple[tuple[str, str], ...] = (
    (ENCODING_UNICODE, "Braille Unicode (8 точек)"),
    (ENCODING_BRF, "BRF — Braille ASCII (США, 6 точек)"),
    (ENCODING_GOST, _GOST_LABEL),
    (ENCODING_LOGOS, _LOGOS_LABEL),
    (ENCODING_CHTENIE, _CHTENIE_LABEL),
)

TARGET_CHOICES: tuple[tuple[str, str], ...] = (
    (ENCODING_BRF, "BRF — Braille ASCII (США, 6 точек)"),
    (ENCODING_UNICODE, "Braille Unicode (8 точек)"),
    (ENCODING_GOST, _GOST_LABEL),
    (ENCODING_LOGOS, _LOGOS_LABEL),
    (ENCODING_CHTENIE, _CHTENIE_LABEL),
)

_BRL_FIRST = 0x2800
_BRL_LAST = 0x28FF


@dataclass(slots=True)
class BrailleTranscodeResult:
    """Результат перекодировки одного файла."""

    input_path: Path
    ok: bool
    output_path: Path | None = None
    message: str = ""
    warnings: list[str] = field(default_factory=list)


def _display_token(token: str) -> str:
    """Развернуть управляющие последовательности таблицы liblouis."""

    if token == "\\s":
        return " "
    if token.startswith("\\x") and len(token) > 2:
        return chr(int(token[2:], 16))
    if "\\" not in token:
        return token
    result: list[str] = []
    index = 0
    while index < len(token):
        if token[index] == "\\" and index + 1 < len(token):
            result.append(token[index + 1])
            index += 2
        else:
            result.append(token[index])
            index += 1
    return "".join(result)


@lru_cache(maxsize=1)
def _brf_tables() -> tuple[dict[str, int], dict[int, str]]:
    """Прочитать таблицу Braille ASCII из поставки liblouis.

    Таблица задаёт соответствие знака печатному символу BRF и маске точек.
    Строчные латинские буквы не входят в стандартный Braille ASCII, но
    некоторые программы пишут их вместо заглавных; считаем их синонимами.
    """

    table = liblouis_tables() / "en-us-brf.dis"
    try:
        text = table.read_text(encoding="utf-8")
    except OSError as exc:
        raise BrailleTranscodeError(f"не найдена таблица Braille ASCII: {table}") from exc

    char_to_mask: dict[str, int] = {}
    mask_to_char: dict[int, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line.startswith("display "):
            continue
        parts = line.split()
        if len(parts) != 3:
            continue
        char = _display_token(parts[1])
        digits = parts[2]
        if not digits.isdigit():
            continue
        mask = 0
        for digit in digits:
            number = int(digit)
            if number == 0:
                continue
            if not 1 <= number <= 8:
                break
            mask |= 1 << (number - 1)
        else:
            char_to_mask[char] = mask
            mask_to_char.setdefault(mask, char)

    if len(mask_to_char) < 64 or 0 not in mask_to_char:
        raise BrailleTranscodeError(
            "таблица Braille ASCII в комплекте неполна: ожидалось 64 клетки"
        )
    for offset in range(26):
        upper = chr(ord("A") + offset)
        lower = chr(ord("a") + offset)
        if upper in char_to_mask:
            char_to_mask.setdefault(lower, char_to_mask[upper])
    return char_to_mask, mask_to_char


def _cell_char_rank(char: str) -> tuple[int, int]:
    """Порядок предпочтения при выборе символа для неоднозначной клетки.

    Одна клетка в ГОСТ-кодировке может значить и букву, и цифру, и знак.
    Для обратной записи из клеток выбираем русскую букву, затем цифру,
    латинскую букву и только потом знак.  На саму клетку выбор не влияет.
    """

    if char in "абвгдеёжзийклмнопрстуфхцчшщъыьэюя":
        return (0, ord(char))
    if char in "АБВГДЕЁЖЗИЙКЛМНОПРСТУФХЦЧШЩЪЫЬЭЮЯ":
        return (1, ord(char))
    if char.isdigit():
        return (2, ord(char))
    if "a" <= char <= "z":
        return (3, ord(char))
    if "A" <= char <= "Z":
        return (4, ord(char))
    return (5, ord(char))


def _parse_cp866_table(
    data: str, expected: int, label: str
) -> tuple[dict[str, int], dict[int, str]]:
    """Разобрать таблицу CP866 и построить обратное соответствие."""

    char_to_mask: dict[str, int] = {}
    candidates: dict[int, list[str]] = {}
    for token in data.split():
        code, mask = token.split(":")
        char = chr(int(code, 16))
        value = int(mask, 16)
        char_to_mask[char] = value
        candidates.setdefault(value, []).append(char)
    if len(char_to_mask) != expected:
        raise BrailleTranscodeError(
            f"таблица {label} повреждена: {len(char_to_mask)} соответствий"
        )
    mask_to_char: dict[int, str] = {}
    for mask, chars in candidates.items():
        if mask == 0:
            continue  # пустая клетка записывается обычным пробелом
        mask_to_char[mask] = min(chars, key=_cell_char_rank)
    mask_to_char[0] = " "
    missing = [mask for mask in range(64) if mask not in mask_to_char]
    if missing:
        raise BrailleTranscodeError(
            f"в таблице {label} не хватает шеститочечных клеток: "
            + ", ".join(str(mask) for mask in missing)
        )
    return char_to_mask, mask_to_char


@lru_cache(maxsize=1)
def _gost_tables() -> tuple[dict[str, int], dict[int, str]]:
    """Таблица ГОСТ Р 58511-2019."""

    return _parse_cp866_table(GOST_TABLE, 222, "ГОСТ-кодировки")


@lru_cache(maxsize=1)
def _logos_tables() -> tuple[dict[str, int], dict[int, str]]:
    """Таблица Logos."""

    return _parse_cp866_table(LOGOS_TABLE, 161, "Logos")


@lru_cache(maxsize=1)
def _chtenie_tables() -> tuple[dict[str, int], dict[int, str]]:
    """Таблица издательства «Чтение» ВОС."""

    return _parse_cp866_table(CHTENIE_TABLE, 222, "«Чтение»")


def _cp866_tables(source: str) -> tuple[dict[str, int], dict[int, str]]:
    if source == ENCODING_GOST:
        return _gost_tables()
    if source == ENCODING_LOGOS:
        return _logos_tables()
    return _chtenie_tables()


def _describe_position(text: str, index: int) -> str:
    # Одиночный CR, CRLF и разрыв страницы — тоже границы строки/страницы.
    # Иначе ошибка после них показывала бы неверный номер строки и столбец.
    line = 1
    column = 1
    position = 0
    while position < index:
        char = text[position]
        if char == "\r":
            if position + 1 < len(text) and text[position + 1] == "\n":
                position += 1
            line += 1
            column = 1
        elif char in "\n\f":
            line += 1
            column = 1
        else:
            column += 1
        position += 1
    return f"строка {line}, позиция {column}"


def _unknown_character(text: str, index: int, char: str, source: str) -> BrailleTranscodeError:
    shown = char if char.isprintable() else f"U+{ord(char):04X}"
    if len(shown) > 1 and shown.startswith("U+"):
        what = shown
    else:
        what = f"«{shown}» (U+{ord(char):04X})"
    if source == ENCODING_UNICODE:
        return BrailleTranscodeError(
            "файл не является готовым Braille Unicode: "
            f"{_describe_position(text, index)} найден обычный символ {what}"
        )
    if source == ENCODING_GOST:
        return BrailleTranscodeError(
            "в ГОСТ-кодировке найден символ, которого нет в её таблице: "
            f"{_describe_position(text, index)} {what}"
        )
    if source == ENCODING_LOGOS:
        return BrailleTranscodeError(
            "в кодировке Logos найден символ, которого нет в её таблице: "
            f"{_describe_position(text, index)} {what}"
        )
    if source == ENCODING_CHTENIE:
        return BrailleTranscodeError(
            "в кодировке «Чтение» найден символ, которого нет в её таблице: "
            f"{_describe_position(text, index)} {what}"
        )
    return BrailleTranscodeError(
        "в BRF найдено недопустимое для Braille ASCII: "
        f"{_describe_position(text, index)} символ {what}"
    )


def unicode_to_cells(text: str) -> str:
    """Проверить текст Braille Unicode и вернуть строку из клеток U+28xx.

    Помимо клеток разрешены переводы строк, разрыв страницы и обычный пробел
    (он считается пустой брайлевской клеткой).  Остальное — ошибка.
    """

    result: list[str] = []
    for index, char in enumerate(text):
        code = ord(char)
        if _BRL_FIRST <= code <= _BRL_LAST:
            result.append(char)
        elif char in " \r\n\f":
            result.append("\u2800" if char == " " else char)
        elif char == "\t":
            raise BrailleTranscodeError(
                "в Braille Unicode найден знак табуляции: "
                f"{_describe_position(text, index)}; замените его пробелами или клетками"
            )
        else:
            raise _unknown_character(text, index, char, ENCODING_UNICODE)
    return "".join(result)


def brf_to_cells(text: str) -> str:
    """Перевести символы Braille ASCII в клетки Unicode."""

    char_to_mask, _ = _brf_tables()
    result: list[str] = []
    for index, char in enumerate(text):
        if char in "\r\n\f":
            result.append(char)
            continue
        mask = char_to_mask.get(char)
        if mask is None:
            raise _unknown_character(text, index, char, ENCODING_BRF)
        result.append(chr(_BRL_FIRST + mask))
    return "".join(result)


def _cp866_to_cells(text: str, source: str) -> str:
    char_to_mask, _ = _cp866_tables(source)
    result: list[str] = []
    for index, char in enumerate(text):
        if char in "\r\n\f":
            result.append(char)
            continue
        if char == " ":
            result.append("\u2800")
            continue
        mask = char_to_mask.get(char)
        if mask is None:
            raise _unknown_character(text, index, char, source)
        result.append(chr(_BRL_FIRST + mask))
    return "".join(result)


def gost_to_cells(text: str) -> str:
    """Перевести русскую ГОСТ-кодировку (CP866) в клетки Unicode Брайля."""

    return _cp866_to_cells(text, ENCODING_GOST)


def logos_to_cells(text: str) -> str:
    """Перевести кодировку Logos (CP866) в клетки Unicode Брайля."""

    return _cp866_to_cells(text, ENCODING_LOGOS)


def chtenie_to_cells(text: str) -> str:
    """Перевести кодировку «Чтение» (CP866) в клетки Unicode Брайля."""

    return _cp866_to_cells(text, ENCODING_CHTENIE)


def cells_to_unicode(cells: str) -> str:
    """Вернуть текст Braille Unicode; пустые клетки остаются U+2800."""

    return cells


def cells_to_brf(cells: str) -> tuple[str, list[str]]:
    """Перевести клетки в Braille ASCII.

    В шеститочечный BRF нельзя перенести точки 7 и 8: они снимаются, как это
    делают другие конверторы кодировок.  Если такие клетки были, возвращается
    предупреждение.
    """

    _, mask_to_char = _brf_tables()
    result: list[str] = []
    lowered = 0
    for index, char in enumerate(cells):
        if char in "\r\n\f":
            result.append(char)
            continue
        code = ord(char)
        if not _BRL_FIRST <= code <= _BRL_LAST:
            raise BrailleTranscodeError(
                "во внутреннем тексте перекодировки найден неожиданный символ "
                f"{_describe_position(cells, index)}: {ord(char):04X}"
            )
        mask = code - _BRL_FIRST
        six = mask & 0x3F
        if six != mask:
            lowered += 1
        char = mask_to_char.get(six)
        if char is None:
            raise BrailleTranscodeError(
                "для клетки с точками " + str(mask) + " в Braille ASCII нет символа"
            )
        result.append(char)
    warnings: list[str] = []
    if lowered:
        warnings.append(
            f"точки 7 и 8 не передаются в BRF: сняты у {lowered} клеток"
        )
    return "".join(result), warnings


def _cells_to_cp866(cells: str, target: str) -> tuple[str, list[str]]:
    _, mask_to_char = _cp866_tables(target)
    names = {
        ENCODING_GOST: ("ГОСТ-кодировку", "ГОСТ-кодировке"),
        ENCODING_LOGOS: ("кодировку Logos", "кодировке Logos"),
        ENCODING_CHTENIE: ("кодировку «Чтение»", "кодировке «Чтение»"),
    }
    acc, loc = names[target]
    result: list[str] = []
    lowered = 0
    for index, char in enumerate(cells):
        if char in "\r\n\f":
            result.append(char)
            continue
        code = ord(char)
        if not _BRL_FIRST <= code <= _BRL_LAST:
            raise BrailleTranscodeError(
                "во внутреннем тексте перекодировки найден неожиданный символ "
                f"{_describe_position(cells, index)}: {ord(char):04X}"
            )
        mask = code - _BRL_FIRST
        mapped = mask_to_char.get(mask)
        if mapped is None:
            six = mask & 0x3F
            mapped = mask_to_char.get(six)
            if mapped is None:
                raise BrailleTranscodeError(
                    "для клетки с точками " + str(mask) + f" в {loc} нет символа"
                )
            lowered += 1
        result.append(mapped)
    warnings: list[str] = []
    if lowered:
        warnings.append(
            f"точки 7 и 8 не переданы в {acc}: сняты у {lowered} клеток"
        )
    return "".join(result), warnings


def cells_to_gost(cells: str) -> tuple[str, list[str]]:
    """Перевести клетки Unicode в ГОСТ-кодировку (CP866).

    Если восьмиточечной клетки нет в таблице ГОСТ, точки 7 и 8 снимаются.
    Пустая клетка записывается обычным пробелом.
    """

    return _cells_to_cp866(cells, ENCODING_GOST)


def cells_to_logos(cells: str) -> tuple[str, list[str]]:
    """Перевести клетки Unicode в кодировку Logos (CP866).

    Если восьмиточечной клетки нет в таблице Logos, точки 7 и 8 снимаются.
    Пустая клетка записывается обычным пробелом.
    """

    return _cells_to_cp866(cells, ENCODING_LOGOS)


def cells_to_chtenie(cells: str) -> tuple[str, list[str]]:
    """Перевести клетки Unicode в кодировку «Чтение» (CP866)."""

    return _cells_to_cp866(cells, ENCODING_CHTENIE)


def convert_cells(text: str, source: str, target: str) -> tuple[str, list[str]]:
    """Перекодировать текст из одной поддерживаемой кодировки в другую."""

    if source not in {item[0] for item in SOURCE_CHOICES}:
        raise BrailleTranscodeError(f"неизвестная исходная кодировка: {source}")
    if target not in {item[0] for item in TARGET_CHOICES}:
        raise BrailleTranscodeError(f"неизвестная выходная кодировка: {target}")
    if source == target:
        raise BrailleTranscodeError(
            "исходная и выходная кодировки совпадают — выберите другую"
        )
    if source == ENCODING_UNICODE:
        cells = unicode_to_cells(text)
    elif source == ENCODING_BRF:
        cells = brf_to_cells(text)
    elif source == ENCODING_GOST:
        cells = gost_to_cells(text)
    elif source == ENCODING_LOGOS:
        cells = logos_to_cells(text)
    else:
        cells = chtenie_to_cells(text)
    if not any(char not in "\r\n\f" for char in cells):
        raise BrailleTranscodeError("файл не содержит брайлевских знаков")
    if target == ENCODING_BRF:
        return cells_to_brf(cells)
    if target == ENCODING_UNICODE:
        return cells_to_unicode(cells), []
    if target == ENCODING_GOST:
        return cells_to_gost(cells)
    if target == ENCODING_LOGOS:
        return cells_to_logos(cells)
    return cells_to_chtenie(cells)


def _decode_input(data: bytes, source: str) -> str:
    if source == ENCODING_UNICODE:
        try:
            return data.decode("utf-8-sig")
        except UnicodeDecodeError:
            pass
        for bom, encoding in (
            (b"\xff\xfe\x00\x00", "utf-32"),
            (b"\x00\x00\xfe\xff", "utf-32"),
            (b"\xff\xfe", "utf-16"),
            (b"\xfe\xff", "utf-16"),
        ):
            if data.startswith(bom):
                try:
                    return data.decode(encoding)
                except UnicodeDecodeError:
                    break
        raise BrailleTranscodeError(
            "Braille Unicode нужно сохранять в UTF-8 (можно с BOM) или UTF-16"
        )
    if source in (ENCODING_GOST, ENCODING_LOGOS, ENCODING_CHTENIE):
        label = {
            ENCODING_GOST: "ГОСТ-кодировка",
            ENCODING_LOGOS: "кодировка Logos",
            ENCODING_CHTENIE: "кодировка «Чтение»",
        }[source]
        try:
            return data.decode("cp866")
        except UnicodeDecodeError as exc:
            raise BrailleTranscodeError(
                f"{label} должна содержать байты CP866; "
                f"встретился недопустимый байт 0x{data[exc.start]:02X} "
                f"в позиции {exc.start + 1}"
            ) from exc
    removed_bom = 0
    if data.startswith(b"\xef\xbb\xbf"):
        data = data[3:]
        removed_bom = 3
    try:
        return data.decode("ascii")
    except UnicodeDecodeError as exc:
        raise BrailleTranscodeError(
            "BRF (Braille ASCII) должен содержать только символы ASCII; "
            f"встретился байт 0x{data[exc.start]:02X} "
            f"в позиции {exc.start + 1 + removed_bom}"
        ) from exc


def _output_path(input_path: Path, output_dir: Path, target: str, overwrite: bool) -> Path:
    if target == ENCODING_BRF:
        suffix, middle = ".brf", "-braille"
    elif target == ENCODING_UNICODE:
        suffix, middle = ".txt", "-unicode"
    elif target == ENCODING_GOST:
        suffix, middle = ".txt", "-gost"
    elif target == ENCODING_LOGOS:
        suffix, middle = ".txt", "-logos"
    else:
        suffix, middle = ".txt", "-chtenie"
    candidate = output_dir / f"{input_path.stem}{middle}{suffix}"
    if overwrite or not candidate.exists():
        return candidate
    for number in range(2, 10000):
        alternative = output_dir / f"{input_path.stem}{middle} ({number}){suffix}"
        if not alternative.exists():
            return alternative
    raise BrailleTranscodeError("не удалось подобрать свободное имя для результата")


def _write_atomic(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    temp.write_bytes(data)
    temp.replace(path)


def transcode_file(
    input_path: str | Path,
    output_dir: str | Path | None = None,
    *,
    source: str,
    target: str,
    overwrite: bool = False,
) -> BrailleTranscodeResult:
    """Перекодировать один готовый брайлевский файл."""

    src = Path(input_path).expanduser().resolve()
    if not src.is_file():
        raise BrailleTranscodeError(f"файл не найден: {src}")
    out_dir = (
        Path(output_dir).expanduser().resolve() if output_dir else src.parent
    )
    out_dir.mkdir(parents=True, exist_ok=True)

    text = _decode_input(src.read_bytes(), source)
    converted, warnings = convert_cells(text, source, target)
    out_path = _output_path(src, out_dir, target, overwrite)
    if target == ENCODING_UNICODE:
        output_encoding = "utf-8"
    elif target == ENCODING_BRF:
        output_encoding = "ascii"
    else:
        output_encoding = "cp866"
    _write_atomic(out_path, converted.encode(output_encoding))
    cells = sum(1 for char in text if _BRL_FIRST <= ord(char) <= _BRL_LAST)
    if source in (ENCODING_BRF, ENCODING_GOST, ENCODING_LOGOS, ENCODING_CHTENIE):
        cells = sum(1 for char in text if char not in "\r\n\f")
    return BrailleTranscodeResult(
        input_path=src,
        ok=True,
        output_path=out_path,
        message=f"готово: {cells} знаков → {out_path.name}",
        warnings=list(warnings),
    )


def transcode_many(
    paths: list[str | Path],
    output_dir: str | Path | None,
    *,
    source: str,
    target: str,
    overwrite: bool = False,
    cancel_event: threading.Event | None = None,
    progress=None,
) -> list[BrailleTranscodeResult]:
    """Перекодировать несколько файлов; ошибка одного не останавливает остальные."""

    results: list[BrailleTranscodeResult] = []
    for index, raw in enumerate(paths, 1):
        if cancel_event is not None and cancel_event.is_set():
            break
        try:
            result = transcode_file(
                raw, output_dir, source=source, target=target, overwrite=overwrite
            )
        except BrailleTranscodeError as exc:
            result = BrailleTranscodeResult(input_path=Path(raw), ok=False, message=str(exc))
        except OSError as exc:
            result = BrailleTranscodeResult(
                input_path=Path(raw), ok=False, message=f"ошибка файловой системы: {exc}"
            )
        results.append(result)
        if progress is not None:
            progress(index, len(paths), result)
    return results


def expand_inputs(inputs: list[str | Path]) -> list[Path]:
    """Развернуть папки: берутся все файлы верхнего уровня выбранной папки."""

    result: list[Path] = []
    for raw in inputs:
        path = Path(raw).expanduser()
        if path.is_dir():
            result.extend(
                sorted(child for child in path.iterdir() if child.is_file())
            )
        else:
            result.append(path)
    return result
