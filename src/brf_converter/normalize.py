from __future__ import annotations

import re
import unicodedata

_LIGATURES = {
    "\ufb00": "ff",
    "\ufb01": "fi",
    "\ufb02": "fl",
    "\ufb03": "ffi",
    "\ufb04": "ffl",
    "\ufb05": "st",
    "\ufb06": "st",
    "\u00c6": "Æ",
    "\u00e6": "æ",
}

# Invisible characters that never carry meaning in a reading document.
_INVISIBLE = (
    "\ufeff",
    "\u200b",
    "\u200c",
    "\u200d",
    "\u2060",
    "\u2061",
    "\u2062",
    "\u2063",
    "\u2064",
    "\ufeff",
)

_MULTISPACE_RE = re.compile(r" {2,}")
_SPACE_BEFORE_PUNCT_RE = re.compile(r" +([,.;:!?…])")
# “ и ‘ могут быть и открывающими, и закрывающими („…“ и ‚…‘), поэтому
# пробелы вокруг них убирает уже разбор направления в russian_rules.py.
_SPACE_AFTER_OPEN_RE = re.compile(r"([(\[{«„‚]+) +")
_SPACE_BEFORE_CLOSE_RE = re.compile(r" +([)\]»”}])")


def normalize_inline(text: str) -> tuple[str, list[str]]:
    """Normalize one block without changing its meaning.

    Keeps ё, stress marks, Latin text and numbers. Returns the cleaned text and
    human-readable warnings.
    """

    warnings: list[str] = []
    if not text:
        return "", warnings

    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = unicodedata.normalize("NFC", text)

    had_replacement = "\ufffd" in text
    for source, target in _LIGATURES.items():
        text = text.replace(source, target)

    # A soft hyphen is a layout hint, not part of the word.
    text = text.replace("\u00ad", "")
    for ch in _INVISIBLE:
        text = text.replace(ch, "")
    # The black diamond is sometimes used as a list bullet in Word documents.
    # It is not in the Russian braille table; normalize it to a standard bullet.
    text = text.replace("♦", "• ")

    out: list[str] = []
    for ch in text:
        if ch in "\n\t":
            out.append(" ")
        elif ch == "\ufffd":
            continue
        elif ch.isspace():
            # NBSP, thin space, narrow no-break space, line/paragraph separator.
            out.append(" ")
        elif unicodedata.category(ch) in {"Cc", "Cf"}:
            # Other control/format characters cannot be shown in Braille.
            continue
        elif ch == "\u00a0":
            out.append(" ")
        elif ch == "\u2011":
            out.append("-")
        else:
            out.append(ch)
    text = "".join(out).strip()

    text = _MULTISPACE_RE.sub(" ", text)
    text = _SPACE_BEFORE_PUNCT_RE.sub(r"\1", text)
    text = _SPACE_AFTER_OPEN_RE.sub(r"\1", text)
    text = _SPACE_BEFORE_CLOSE_RE.sub(r"\1", text)
    text = text.strip()

    if had_replacement:
        warnings.append("в исходнике были символы-заменители U+FFFD; они удалены")
    return text, warnings


def normalize_for_compare(text: str) -> str:
    """Aggressive normalization used only by tests and diagnostics."""

    text, _ = normalize_inline(text)
    return _MULTISPACE_RE.sub(" ", text).strip()


def has_cyrillic(text: str) -> bool:
    return any("\u0400" <= ch <= "\u04ff" for ch in text)
