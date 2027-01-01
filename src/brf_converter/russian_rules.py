from __future__ import annotations

"""Правила русской брайлевской записи, которые не выполняет liblouis сам.

Таблицы liblouis переводят буквы, цифры и знаки, но в нескольких случаях
им нужна помощь:

* закрывающая «лапка» U+201C в паре „…“ неотличима по коду от открывающей
  кавычки U+201C в паре “…” — направление определяется по соседним знакам;
* у квадратных скобок, которые могут совпасть с буквами «ъ» и «ь»,
  по ГОСТ Р 58511-2019 (6.3.3, примечание 5) ставится опознавательная
  точка 6; если она нужна у одной скобки пары, она ставится у обеих;
* в телефонных номерах после дефисов, разделяющих группы цифр, цифровой
  знак не повторяется (ГОСТ Р 58511-2019, примечание к 6.2.3).

Преобразования не меняют смысл текста и не трогают обычные диапазоны,
даты и арифметические записи.
"""

import re


_OPENING_QUOTES = "\u201a\u201e"  # ‚ „
_UNAMBIGUOUS_CLOSING_QUOTES = "\u201d\u201f"  # ” ‟
_AMBIGUOUS_QUOTES = "\u2018\u201c"  # ‘ “: бывают и открывающими, и закрывающими
_RIGHT_SINGLE_QUOTE = "\u2019"  # ’: закрывающая кавычка или апостроф

# После закрывающей кавычки не может сразу начинаться новое слово.
_AFTER_CLOSING = set(".,;:!?…)]}»”’—–-")
# Перед открывающей кавычкой допустимы начало строки, пробел и эти знаки.
_BEFORE_OPENING = set("([{«„‚‘“‹〈⟨-–—/")

_VOWELS = set("аеёиоуыэюяАЕЁИОУЫЭЮЯaeiouyAEIOUY")
_EMPHASIS_MARKERS = set("\ue000\ue001\ue002\ue003\u2838\u283b")


def _visible_neighbor(text: str, index: int, step: int) -> str:
    """Соседний видимый знак, пропуская внутренние пометки курсива/жирного."""

    at = index + step
    while 0 <= at < len(text) and text[at] in _EMPHASIS_MARKERS:
        at += step
    return text[at] if 0 <= at < len(text) else ""


def canonicalize_directional_quotes(text: str) -> str:
    """Привести направленные типографские кавычки к однозначным «ёлочкам».

    Braille не различает рисунок кавычек: все открывающие обозначаются
    клеткой 236, все закрывающие — 356 (ГОСТ Р 58511-2019, 6.5.1). Поэтому
    для перевода достаточно знать направление. Прямые кавычки здесь не
    меняются: их разбирает таблица liblouis. Типографский апостроф внутри
    слова становится обычным апострофом, а закрывающая одиночная кавычка —
    такой же закрывающей «ёлочкой».
    """

    if not any(
        ch in _OPENING_QUOTES
        or ch in _UNAMBIGUOUS_CLOSING_QUOTES
        or ch in _AMBIGUOUS_QUOTES
        or ch == _RIGHT_SINGLE_QUOTE
        for ch in text
    ):
        return text

    out: list[str] = []
    open_single_quotes = 0
    for index, char in enumerate(text):
        if char in _OPENING_QUOTES:
            out.append("«")
            if char == "\u201a":  # ‚ открывает одиночную низко-высокую пару
                open_single_quotes += 1
        elif char in _UNAMBIGUOUS_CLOSING_QUOTES:
            out.append("»")
        elif char in _AMBIGUOUS_QUOTES:
            following = _visible_neighbor(text, index, 1)
            preceding = _visible_neighbor(text, index, -1)
            if following and not following.isspace() and following not in _AFTER_CLOSING:
                out.append("«")
                if char == "\u2018":
                    open_single_quotes += 1
            elif (
                preceding
                and not preceding.isspace()
                and preceding not in _BEFORE_OPENING
            ):
                out.append("»")
                if char == "\u2018" and open_single_quotes:
                    open_single_quotes -= 1
            else:
                out.append("«")
                if char == "\u2018":
                    open_single_quotes += 1
        elif char == _RIGHT_SINGLE_QUOTE:
            following = _visible_neighbor(text, index, 1)
            preceding = _visible_neighbor(text, index, -1)
            after_space = _visible_neighbor(text, index + 1, 1) if following.isspace() else ""
            possessive_s = preceding in "sS" and after_space.isalpha()
            if following and (following.isalnum() or following == "_"):
                # Апостроф внутри слова: «Д’Артаньян», «rock’n’roll».
                out.append("'")
            elif open_single_quotes and not possessive_s:
                # Закрывающая кавычка одиночной пары ‘…’ или ‚…‘.
                out.append("»")
                open_single_quotes -= 1
            else:
                # Английское притяжательное students’ books — апостроф.
                out.append("'")
        else:
            out.append(char)
    result = "".join(out)
    # Пробелы у уже однозначных кавычек по правилам русского Брайля не нужны.
    # Оставляем их только для прямых кавычек, направление которых ещё не знает
    # наш разбор, — ими занимается таблица liblouis.
    result = re.sub(r"(?<=«)[ \t]+", "", result)
    result = re.sub(r"[ \t]+(?=»)", "", result)
    return result


def _could_be_consonant(char: str) -> bool:
    return char.isalpha() and char not in _VOWELS


def add_square_bracket_recognition_dots(text: str) -> str:
    """Пометить квадратные скобки, которые можно спутать с буквами.

    ГОСТ Р 58511-2019 (6.3.3, примечание 5) разрешает не ставить
    опознавательную точку 6 в начале слова, перед цифрой или знаком
    препинания и после гласной, цифры или знака препинания. Скобка после
    согласной перед продолжением слова может читаться как «ъ», а после
    согласной — как «ь»; в таких парах точка 6 ставится у обеих скобок.

    liblouis принимает для таких скобок служебные символы U+F508/U+F509.
    """

    stack: list[int] = []
    marked: set[int] = set()

    def opening_ambiguous(index: int) -> bool:
        following = _visible_neighbor(text, index, 1)
        return _could_be_consonant(
            _visible_neighbor(text, index, -1)
        ) and (
            not following
            or following.isspace()
            or following.isalpha()
        )

    for index, char in enumerate(text):
        if char == "[":
            stack.append(index)
        elif char == "]":
            closing_ambiguous = _could_be_consonant(
                _visible_neighbor(text, index, -1)
            )
            if stack:
                opening = stack.pop()
                if opening_ambiguous(opening) or closing_ambiguous:
                    marked.add(opening)
                    marked.add(index)
            elif closing_ambiguous:
                # Одиночная закрывающая скобка после согласной тоже может
                # читаться как «ь» — ГОСТ не требует обязательно пары.
                marked.add(index)
    # Одиночная открывающая скобка после согласной.
    marked.update(opening for opening in stack if opening_ambiguous(opening))

    if not marked:
        return text
    return "".join(
        "\uf508"
        if index in marked and char == "["
        else "\uf509"
        if index in marked and char == "]"
        else char
        for index, char in enumerate(text)
    )


def prepare_source_text(text: str) -> str:
    """Подготовить строку к переводу, не меняя её читательского смысла."""

    prepared = add_square_bracket_recognition_dots(canonicalize_directional_quotes(text))
    # В ru-litbrl.ctb знак номера и параграфа «съедает» любой следующий
    # пробел. Перед цифрой это по ГОСТ (знак не отделяют от цифрового знака),
    # а перед словом пробел обязателен. Неразрывный пробел таблица не ловит
    # правилом «№\\s», но выводит обычной пустой клеткой.
    return re.sub(
        r"([№§])[ \t]+(?=[^ \t\d№§])",
        lambda match: match.group(1) + "\u00a0",
        prepared,
    )


_PHONE_TOKEN = re.compile(r"<#?([A-J]{1,4})>|#([A-J]{1,4})")
_PHONE_CHAIN = re.compile(
    r"(?:<#?[A-J]{1,4}>|#[A-J]{1,4})"
    r"(?:[ -]?(?:<#?[A-J]{1,4}>|#[A-J]{1,4}))+"
)


_SOURCE_PHONE_CANDIDATE = re.compile(r"\+?\d(?:[\d \t()\-\u2010-\u2015\u2212]*\d)?")
_SOURCE_PHONE_SEPARATOR = re.compile(r"[\-\u2010-\u2015\u2212]")
_PHONE_CUE = re.compile(
    r"(?<![а-яёa-z])(?:"
    r"(?:мой|наш|сотовый|контактный|мобильный)\s+номер|"
    r"телефоне(?=\s*[:—–-])|"
    r"телефон(?:а|у|ы|ов|ам|ами|ах)?|тел|мобильн\w*|моб|факс\w*|"
    r"дозвон\w*|позвон\w*|звон\w*|"
    r"telephone|phone|tel|fax|mobile|call"
    r")\.?(?![а-яёa-z])",
    re.IGNORECASE,
)
_CELL_DIGITS = str.maketrans("ABCDEFGHIJ", "1234567890")
# В готовом BRF односимвольные пометки курсива (456) и жирного (12456)
# выглядят как «_» и «]». Внутри номера они могут стоять между цифрами
# или перед цифровым знаком и не должны разрывать распознавание телефона.
_RAW_EMPHASIS_MARKERS = set("_]")


def _is_unambiguous_phone_shape(raw: str, groups: list[str]) -> bool:
    """Полный номер с кодом или номер, явно начинающийся с «+».

    Короткие цепочки из 2–3 групп без подписи «тел.», «телефон», «факс»
    могут быть диапазоном или арифметикой, поэтому их без контекста не
    трогаем. Полный российский номер с кодом страны (11 цифр, группы
    1-3-3-2-2) или номер, начинающийся с «+», распознаётся надёжно.
    """

    total = sum(map(len, groups))
    if not 10 <= total <= 15 or len(groups) < 3:
        return False
    if not _is_phone_with_cue(groups, has_plus=raw.startswith("+")):
        return False
    return raw.startswith("+") or len(groups[0]) == 1


def _is_phone_with_cue(groups: list[str], *, has_plus: bool = False) -> bool:
    """Правдоподобная группировка номера при уже известной подписи.

    Не всякая последовательность чисел после слова «телефон» является
    одним номером: соседняя арифметика через пробел не должна попадать
    в тот же номер. У телефона последние две группы — по две цифры
    (352-XX-XX, 123-45-67, 8-800-555-35-35); у одинаково разбитого
    номера допускаются группы по три (123-456-789). Более длинные
    цепочки после короткой первой группы считаются отдельными числами.
    """

    count = len(groups)
    total = sum(map(len, groups))
    if count < 2 or count > 5 or not 5 <= total <= 15:
        return False
    if any(not 1 <= len(group) <= 4 for group in groups):
        return False
    if has_plus:
        return len(groups[-1]) >= 2
    if count == 2:
        return all(len(group) in (2, 3, 4) for group in groups)
    if all(len(group) == 3 for group in groups):
        return True
    if len(groups[-1]) != 2 or len(groups[-2]) != 2:
        return False
    if any(len(group) not in (2, 3) for group in groups[1:]):
        return False
    first_length = len(groups[0])
    if first_length == 1:
        return count <= 5
    if first_length in (2, 3):
        return count <= 4
    return first_length == 4 and count == 3


def _has_phone_cue(text: str, start: int, end: int) -> bool:
    # Подпись обычно стоит непосредственно перед номером. Берём последнюю
    # подпись и не пропускаем её через границу предложения, иначе «телефон»
    # из предыдущей фразы объяснил бы следующее за ней арифметическое число.
    window = text[max(0, start - 80) : start]
    before = list(_PHONE_CUE.finditer(window))
    if before:
        gap = window[before[-1].end() :]
        # Подпись относится к ближайшему числу. Если между ней и этим
        # числом уже есть цифры, перед нами следующее число того же
        # перечисления, а не ещё одна подпись.
        if not re.search(r"[.!?…\n\d]", gap):
            return True
    # Встречается и обратный порядок: «495-123-45-67 — телефон.»
    following = text[end : end + 48].lstrip(" \t\r\n—–:-(")
    return bool(_PHONE_CUE.match(following))


def confirmed_phone_numbers(text: str) -> tuple[str, ...]:
    """Найти в исходном тексте номера, к дефисам которых применимо 6.2.3.

    Возвращает последовательности только из цифр, чтобы сопоставить их с
    клетками готового BRF. Распознаются полные номера с кодом, номера с
    явным «+» и номера, перед которыми стоит подпись «тел.», «телефон»,
    «моб.», «факс», «звон…», phone/tel/fax/mobile/call.
    """

    # Пометки курсива и жирного — тоже часть строки, которую получает
    # переводчик. Они не должны разрывать подпись «телефон» или группы цифр.
    text = "".join(char for char in text if char not in _EMPHASIS_MARKERS)
    confirmed_spans: list[tuple[int, int, str]] = []
    for match in _SOURCE_PHONE_CANDIDATE.finditer(text):
        raw = match.group(0)
        group_matches = list(re.finditer(r"\d+", raw))
        # Регулярное выражение для поиска берёт всю цепочку цифр, пробелов
        # и дефисов. В ней может быть написано несколько чисел подряд.
        # Проверяем каждый связный кусок отдельно, чтобы телефон не
        # «поглощал» соседнюю арифметику или диапазон.
        for first in range(len(group_matches)):
            for last in range(first + 1, len(group_matches)):
                start_in_raw = group_matches[first].start()
                end_in_raw = group_matches[last].end()
                candidate = raw[start_in_raw:end_in_raw]
                if not _SOURCE_PHONE_SEPARATOR.search(candidate):
                    continue
                # Нельзя обрывать распознавание посреди следующего числа
                # (после цифры сразу стоит дефис его следующей группы).
                if start_in_raw > 0 and raw[start_in_raw - 1] in "-–—−":
                    continue
                if end_in_raw < len(raw) and raw[end_in_raw] in "-–—−":
                    continue
                groups = [item.group(0) for item in group_matches[first : last + 1]]
                start = match.start() + start_in_raw
                end = match.start() + end_in_raw
                typical = _is_unambiguous_phone_shape(candidate, groups)
                # Подпись перед числом может относиться к короткому
                # местному номеру; подпись после числа — только ко всему
                # кандидату, иначе она оправдала бы лишние группы слева.
                by_before_cue = (
                    _is_phone_with_cue(groups, has_plus=candidate.startswith("+"))
                    and _has_phone_cue(text, start, start)
                )
                by_after_cue = (
                    start == match.start()
                    and end == match.end()
                    and _is_phone_with_cue(groups, has_plus=candidate.startswith("+"))
                    and _has_phone_cue(text, end, end)
                )
                if typical or by_before_cue or by_after_cue:
                    confirmed_spans.append((start, end, "".join(groups)))
    # Короткий префикс длинного номера сам по себе не отдельный телефон:
    # иначе те же цифры в соседней арифметике тоже считались бы номером.
    result: set[str] = set()
    for start, end, digits in confirmed_spans:
        contained = any(
            other_start <= start
            and other_end >= end
            and (other_end - other_start) > (end - start)
            for other_start, other_end, _ in confirmed_spans
        )
        if not contained:
            result.add(digits)
    return tuple(sorted(result))


def phone_number_sign_fix(
    text: str, *, confirmed_digits: tuple[str, ...] = ()
) -> tuple[str, tuple[int, ...]]:
    """Убрать лишние цифровые знаки после дефисов телефона.

    Возвращает исправленный BRF и позиции удалённых клеток в исходной
    строке. Позиции нужны разбивке на переносы, чтобы сдвинуть её метки.
    """

    original_positions = [
        index for index, char in enumerate(text) if char not in _RAW_EMPHASIS_MARKERS
    ]
    scan_text = "".join(text[index] for index in original_positions)
    # Пробелы, дефисы и клетки цифр разбираем без пометок выделения.
    # На выходе удаляем только настоящие цифровые знаки исходной строки:
    # пометки курсива и жирного остаются на своих местах.
    text_for_scan = scan_text
    removed: set[int] = set()
    confirmed = set(confirmed_digits)
    for chain_match in _PHONE_CHAIN.finditer(text_for_scan):
        chain = chain_match.group(0)
        tokens = list(_PHONE_TOKEN.finditer(chain))
        cell_groups = [
            token.group(1) if token.group(1) is not None else token.group(2)
            for token in tokens
        ]
        # В одной цепочке клеток через пробелы могут стоять и телефон,
        # и соседняя арифметика. Проверяем каждый связный кусок: исправлять
        # можно только дефисы, принадлежащие подтверждённому телефону.
        for first in range(len(tokens)):
            for last in range(first + 1, len(tokens)):
                part = tokens[first : last + 1]
                gaps = [
                    chain[previous.end() : token.start()]
                    for previous, token in zip(part, part[1:])
                ]
                hyphenated = any(gap == "-" for gap in gaps)
                if not hyphenated:
                    continue
                groups = cell_groups[first : last + 1]
                raw_digits = "".join(groups).translate(_CELL_DIGITS)
                raw_part = chain[part[0].start() : part[-1].end()]
                if raw_digits not in confirmed and not _is_unambiguous_phone_shape(
                    raw_part, groups
                ):
                    continue
                for gap, previous_token, token in zip(gaps, part, part[1:]):
                    # После дефиса цифровой знак не повторяется по ГОСТ.
                    # Внутри одной группы он мог появиться только потому,
                    # что пометка курсива/жирного временно прервала число;
                    # такую лишнюю клетку тоже убираем. Перед группой после
                    # пробела или в скобках цифровой знак сохраняется.
                    interrupted_group = (
                        gap == ""
                        and previous_token.group(0).startswith("#")
                        and token.group(0).startswith("#")
                    )
                    if gap == "-" or interrupted_group:
                        clean_position = (
                            chain_match.start()
                            + token.start()
                            + token.group(0).index("#")
                        )
                        removed.add(original_positions[clean_position])
    if not removed:
        return text, ()
    ordered = tuple(sorted(removed))
    fixed = "".join(char for index, char in enumerate(text) if index not in removed)
    return fixed, ordered


def fix_phone_number_signs(
    text: str, *, confirmed_digits: tuple[str, ...] = ()
) -> str:
    """Только исправленный BRF, без служебных позиций для переносов."""

    return phone_number_sign_fix(text, confirmed_digits=confirmed_digits)[0]
