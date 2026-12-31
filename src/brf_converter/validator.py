from __future__ import annotations

import re


def validate_brf(
    content: str, *, width: int = 40, allow_form_feed: bool = False
) -> list[str]:
    """Validate the final six-dot BRF text.

    Returns a list of problems; an empty list means the basic invariants hold.
    """

    problems: list[str] = []
    if not content:
        return ["пустой BRF-файл"]
    if any(ord(ch) > 127 for ch in content):
        problems.append("в BRF есть символы вне ASCII")
    forbidden = [
        ch for ch in content
        if ord(ch) < 32 and ch not in "\r\n" and not (allow_form_feed and ch == "\f")
    ]
    if forbidden:
        problems.append("в BRF есть недопустимые управляющие символы")
    if "\f" in content and not allow_form_feed:
        problems.append("в BRF найден разрыв страницы (form feed)")

    lines = content.replace("\f", "").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    if not lines:
        problems.append("в BRF нет строк")
    empty = [i + 1 for i, line in enumerate(lines) if line == ""]
    if empty:
        problems.append("пустые строки в BRF: " + ", ".join(map(str, empty[:10])))
    long_lines = [i + 1 for i, line in enumerate(lines) if len(line) > width]
    if long_lines:
        problems.append(
            f"строки длиннее {width} ячеек: " + ", ".join(map(str, long_lines[:10]))
        )
    for i, line in enumerate(lines, 1):
        if line and line.rstrip() != line:
            problems.append(f"строка {i} заканчивается пробелами")
            break
        if line and not line.strip():
            problems.append(f"строка {i} состоит только из пробелов")
            break
    return problems


def validate_clean_text(content: str) -> list[str]:
    problems: list[str] = []
    if not content.strip():
        problems.append("пустой очищенный текст")
    lines = content.splitlines()
    if any(not line.strip() for line in lines):
        problems.append("в очищенном тексте есть пустые строки")
    if "\ufffd" in content:
        problems.append("в очищенном тексте есть символ-заменитель U+FFFD")
    return problems


def validate_emotion_text(content: str) -> list[str]:
    """Check the plain-text companion intended for eMotion's own translator."""

    problems: list[str] = []
    if not content.strip():
        problems.append("пустой текст для eMotion")
    if "\ufeff" in content:
        problems.append("в тексте для eMotion осталась метка BOM")
    if "\r\n" not in content:
        problems.append("текст для eMotion должен использовать окончания строк CRLF")
    elif "\n" in content.replace("\r\n", "") or "\r" in content.replace("\r\n", ""):
        problems.append("в тексте для eMotion есть одиночные CR или LF")
    lines = content.replace("\r\n", "\n").split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    if any(not line.strip() for line in lines):
        problems.append("в тексте для eMotion есть пустая строка")
    if "•" in content:
        problems.append("в тексте для eMotion остался маркер списка •")
    if "\ufffd" in content:
        problems.append("в тексте для eMotion есть символ-заменитель U+FFFD")
    if re.search(r",[ \t]+", content):
        problems.append("в тексте для eMotion есть пробел после запятой")
    if re.search(r";[ \t]+", content):
        problems.append("в тексте для eMotion есть пробел после точки с запятой")
    if re.search(r"[№§][ \t]+(?=[№§\d])", content):
        problems.append(
            "в тексте для eMotion есть пробел после знака номера или параграфа перед числом"
        )
    return problems
