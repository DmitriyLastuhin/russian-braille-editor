from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

from .paths import resource_root


class SpellcheckError(RuntimeError):
    """The bundled Russian spelling dictionary could not be loaded."""


RUSSIAN_WORD_RE = re.compile(r"[А-Яа-яЁё]+(?:-[А-Яа-яЁё]+)*")

_checker: "RussianSpellchecker | None" = None


@lru_cache(maxsize=1)
def frequent_russian_words() -> frozenset[str]:
    """Частые русские слова из списка FrequencyWords (OpenSubtitles, 2018).

    Список используется только как дополнительный фильтр для автозамены:
    заменять неизвестное слово на словарное можно лишь тогда, когда
    предлагаемое слово действительно распространено.  Это отсекает замены
    сленга и обрывков на случайные словарные слова.
    """

    path = resource_root() / "assets" / "ru_frequency_50k.txt"
    try:
        lines = path.read_text("utf-8").splitlines()
    except OSError:
        return frozenset()
    return frozenset(
        parts[0].lower().replace("ё", "е")
        for line in lines
        if (parts := line.split())
    )


def is_frequent_russian_word(word: str) -> bool:
    return word.lower().replace("ё", "е") in frequent_russian_words()


class RussianSpellchecker:
    """Offline Russian spelling with Hunspell plus OpenCorpora morphology.

    Hunspell (spylls) supplies spell checks and suggestions.  OpenCorpora
    (pymorphy3) recognizes many modern and compound word forms that are absent
    from the older Hunspell word list, which reduces false alarms.
    """

    def __init__(self, dictionary_base: Path | None = None) -> None:
        try:
            from spylls.hunspell import Dictionary
            import pymorphy3
        except Exception as exc:
            raise SpellcheckError(
                "не загружен русский орфографический движок; "
                "проверьте установку spylls и pymorphy3"
            ) from exc
        base = dictionary_base or (
            resource_root() / "assets" / "dictionaries" / "ru_RU"
        )
        base = Path(base)
        if not (base.with_suffix(".aff").is_file() and base.with_suffix(".dic").is_file()):
            raise SpellcheckError(f"не найден русский словарь: {base}")
        try:
            self._hunspell = Dictionary.from_files(str(base))
            self._morph = pymorphy3.MorphAnalyzer(lang="ru")
        except Exception as exc:
            raise SpellcheckError(f"не удалось загрузить русский словарь: {exc}") from exc
        self._cache: dict[str, bool] = {}

    def is_correct(self, word: str) -> bool:
        """Return whether a Russian word is known in either dictionary."""

        cached = self._cache.get(word)
        if cached is not None:
            return cached
        # Abbreviations such as МЧС and numerals written as letters should not
        # become spelling errors. Mixed-alphabet words are reported separately.
        if len(word) <= 1 or word.isupper():
            result = True
        else:
            result = bool(self._hunspell.lookup(word))
            if not result and "-" in word:
                parts = [part for part in word.split("-") if part]
                result = bool(parts) and all(self.is_correct(part) for part in parts)
            if not result:
                try:
                    result = any(parse.is_known for parse in self._morph.parse(word))
                except Exception:
                    result = False
        self._cache[word] = result
        return result

    def suggest(self, word: str, limit: int = 5) -> tuple[str, ...]:
        """Return a few Hunspell suggestions (may be empty)."""

        result: list[str] = []
        try:
            for suggestion in self._hunspell.suggest(word):
                if suggestion not in result:
                    result.append(suggestion)
                if len(result) >= limit:
                    break
        except Exception as exc:
            raise SpellcheckError(f"не удалось подобрать замену: {exc}") from exc
        return tuple(result)


def get_russian_spellchecker() -> RussianSpellchecker:
    global _checker
    if _checker is None:
        _checker = RussianSpellchecker()
    return _checker
