from __future__ import annotations

"""BRL для русского брайлевского кода Braille eMotion.

Стандартный BRF содержит Braille ASCII и читается eMotion при коде US.
В русском коде дисплей пропускает символы через таблицу ru-comp8, поэтому
каждую шеститочечную клетку нужно записать другим символом. Здесь собрано
соответствие для всех 64 клеток: русские буквы в CP866 дают литературные
точки, знаки и цифры — остальные комбинации.

Две клетки не имеют подходящего печатного символа в CP866:

* точки 1–2–3–6 (латинская V) — управляющий байт 0x16;
* точки 1–3–4–5–6 (латинская Y) — управляющий байт 0x19.

Оба соответствия следуют из ru-comp8 и проверены программно. На реальном
дисплее пользователь подтвердил работу обоих байтов: 0x16 показал V,
0x19 — Y.
"""

from .validator import validate_brf


RUSSIAN_BRL_SUFFIX = "-braille-ru.brl"

# Индекс символа в этой строке равен маске клетки: бит 0 — точка 1, ...
BRAILLE_ASCII = " A1B'K2L@CIF/MSP\"E3H9O6R^DJG>NTQ,*5<-U8V.%[$+X!&;:4\\0Z7(_?W]#Y)="

# Для маски 0..63 выбран печатный символ CP866; для 39 и 61 — управляющие
# байты. Символы подобраны по таблице liblouis ru-comp8.utb.
RUSSIAN_CODE_CARRIERS: tuple[str, ...] = (
    " ", "а", "1", "б", ".", "к", "2", "л", '"', "ц", "и", "ф", "/", "м", "с", "п",
    "!", "е", "3", "х", "9", "о", "6", "р", ">", "д", "ж", "г", ")", "н", "т", "ч",
    ",", "ё", "5", "(", "-", "у", "8", "\x16", ":", "%", "э", "я", "`", "щ", "ы", "й",
    "<", "ш", "4", "ю", "0", "з", "7", "ъ", "_", "?", "в", "~", "#", "\x19", "ь", "=",
)

if len(BRAILLE_ASCII) != 64 or len(set(BRAILLE_ASCII)) != 64:
    raise RuntimeError("таблица Braille ASCII должна содержать 64 уникальные клетки")
if len(RUSSIAN_CODE_CARRIERS) != 64 or len(set(RUSSIAN_CODE_CARRIERS)) != 64:
    raise RuntimeError("таблица русского BRL должна содержать 64 уникальных символа")

_CARRIER_BYTES = tuple(char.encode("cp866") for char in RUSSIAN_CODE_CARRIERS)
if any(len(raw) != 1 for raw in _CARRIER_BYTES):
    raise RuntimeError("каждый символ русского BRL должен занимать один байт CP866")

_BYTE_FOR_MASK = tuple(raw[0] for raw in _CARRIER_BYTES)
_BRAILLE_FOR_CARRIER = {
    carrier: BRAILLE_ASCII[mask]
    for mask, carrier in enumerate(RUSSIAN_CODE_CARRIERS)
}
_CONTROLS = "\r\n\f"


def encode_russian_brl(brf: str | bytes) -> bytes:
    """Перекодировать готовый шеститочечный BRF в BRL для русского кода.

    Результат — однобайтовая CP866, по одному байту на клетку. Переводы
    строк CRLF и разрыв страницы FF сохраняются без изменений. Поэтому
    ширина строк и разбиение на страницы остаются такими же, как в BRF.
    """

    if isinstance(brf, bytes):
        try:
            text = brf.decode("ascii")
        except UnicodeDecodeError as exc:
            raise ValueError("BRF для русского BRL должен быть в ASCII") from exc
    elif isinstance(brf, str):
        text = brf
    else:
        raise TypeError("ожидается строка или байты BRF")

    result = bytearray()
    for position, char in enumerate(text, 1):
        if char in _CONTROLS:
            result.append(ord(char))
            continue
        if ord(char) > 127:
            raise ValueError(
                f"в BRF найден символ вне ASCII в позиции {position}: U+{ord(char):04X}"
            )
        try:
            mask = BRAILLE_ASCII.index(char)
        except ValueError as exc:
            raise ValueError(
                f"в BRF найден недопустимый символ в позиции {position}: {char!r}"
            ) from exc
        result.append(_BYTE_FOR_MASK[mask])
    return bytes(result)


def decode_russian_brl(data: bytes) -> str:
    """Обратное преобразование русского BRL в канонический шеститочечный BRF."""

    if not isinstance(data, bytes):
        raise TypeError("ожидаются байты русского BRL")
    try:
        text = data.decode("cp866")
    except UnicodeDecodeError as exc:
        raise ValueError(f"русский BRL не является корректной CP866: {exc}") from exc

    result: list[str] = []
    for position, char in enumerate(text, 1):
        if char in _CONTROLS:
            result.append(char)
            continue
        try:
            result.append(_BRAILLE_FOR_CARRIER[char])
        except KeyError as exc:
            raise ValueError(
                f"в русском BRL недопустимый символ в позиции {position}: "
                f"U+{ord(char):04X}"
            ) from exc
    return "".join(result)


def validate_russian_brl(
    data: bytes, *, width: int = 40, allow_form_feed: bool = False
) -> list[str]:
    """Проверить русский BRL через обратное декодирование в BRF."""

    try:
        brf = decode_russian_brl(data)
    except ValueError as exc:
        return [str(exc)]
    return validate_brf(brf, width=width, allow_form_feed=allow_form_feed)
