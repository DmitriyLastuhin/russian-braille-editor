from __future__ import annotations

import os
import subprocess
from pathlib import Path

from .paths import liblouis_bin, liblouis_tables


class BrailleEngineError(RuntimeError):
    pass


_CAPITAL_TABLE = {
    "literary": "ru-litbrl.ctb",
    "detailed": "ru-litbrl-detailed.utb",
}


def _environment() -> dict[str, str]:
    env = os.environ.copy()
    tables = str(liblouis_tables())
    env["LOUIS_TABLEPATH"] = tables
    # Avoid inheriting a user-specific locale which could break the CLI I/O.
    env["LC_ALL"] = "C.UTF-8"
    return env


def translate_lines(
    texts: list[str],
    *,
    capital_mode: str = "literary",
    timeout: int = 120,
) -> tuple[list[str], list[str]]:
    """Translate text lines to six-dot Braille ASCII (BRF).

    Returns one BRF string per input line and a list of non-fatal messages.
    liblouis preserves input newlines, which lets us translate a whole document
    in one process while keeping logical blocks separate.
    """

    if capital_mode not in _CAPITAL_TABLE:
        raise ValueError(f"unknown capital mode: {capital_mode!r}")
    if not texts:
        return [], []
    if any("\n" in text or "\r" in text for text in texts):
        raise ValueError("translate_lines expects one line per block")

    exe = liblouis_bin()
    tables = liblouis_tables()
    if not exe.is_file():
        raise BrailleEngineError(f"не найден liblouis: {exe}")
    table = tables / _CAPITAL_TABLE[capital_mode]
    display = tables / "ru-brf.dis"
    for path in (table, display):
        if not path.is_file():
            raise BrailleEngineError(f"не найдена таблица liblouis: {path}")

    payload = "\n".join(texts).encode("utf-8")
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        proc = subprocess.run(
            [str(exe), "-f", "-d", str(display), str(table)],
            input=payload,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=_environment(),
            timeout=timeout,
            creationflags=flags,
        )
    except subprocess.TimeoutExpired as exc:
        raise BrailleEngineError("liblouis не ответил вовремя") from exc
    except OSError as exc:
        raise BrailleEngineError(f"не удалось запустить liblouis: {exc}") from exc

    raw = proc.stdout
    stderr = proc.stderr.decode("utf-8", "replace")
    messages = [line for line in stderr.splitlines() if line.strip()]
    if proc.returncode != 0:
        detail = "; ".join(messages) or f"код {proc.returncode}"
        raise BrailleEngineError(f"ошибка перевода Брайля: {detail}")

    try:
        decoded = raw.decode("ascii")
    except UnicodeDecodeError as exc:
        raise BrailleEngineError("переводчик выдал не-ASCII результат") from exc

    lines = decoded.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    if len(lines) != len(texts):
        raise BrailleEngineError(
            f"число строк Брайля ({len(lines)}) не совпало с числом блоков ({len(texts)})"
        )
    return lines, messages


def translate_text(text: str, *, capital_mode: str = "literary") -> str:
    """Convenience wrapper for tests: translate plain UTF-8 text."""

    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    source = normalized.split("\n")
    if source and source[-1] == "":
        source.pop()
    result, _ = translate_lines(source or [""], capital_mode=capital_mode)
    return "\n".join(result)


def brf_character_set() -> set[str]:
    """Return the ASCII characters that occur in six-dot Braille ASCII."""

    return set(" !\"#$%&'()*+,-./0123456789:;<=>?@ABCDEFGHIJKLMNOPQRSTUVWXYZ[\\]^_`abcdefghijklmnopqrstuvwxyz{|}~")

