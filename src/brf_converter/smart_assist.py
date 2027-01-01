from __future__ import annotations

"""Необязательный локальный умный корректор на YandexGPT-5 Lite 8B.

Модель не входит в комплект: она скачивается по явной команде в пользовательскую
папку. После загрузки всё выполняется локально. Наружу уходит только запрос
на скачивание модели, но не текст книги.
"""

import hashlib
import json
import os
import re
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.request
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from pathlib import Path
from typing import Callable

from .models import Block
from .paths import resource_root


SMART_MODEL_FILENAME = "YandexGPT-5-Lite-8B-instruct-Q4_K_M.gguf"
SMART_MODEL_SIZE = 4_920_741_184
SMART_MODEL_SHA256 = "d9ff5b826f20fbcc2f898f9f2349ac21241579f8fbb79cd32148a333623ba228"
SMART_MODEL_REVISION = "9fe287d2f512503046bb008aed350f2b4bbb903d"
SMART_MODEL_REPO = "yandex/YandexGPT-5-Lite-8B-instruct-GGUF"
SMART_MODEL_URL = (
    f"https://huggingface.co/{SMART_MODEL_REPO}/resolve/"
    f"{SMART_MODEL_REVISION}/{SMART_MODEL_FILENAME}"
)
SMART_MODEL_LICENSE_URL = (
    f"https://huggingface.co/{SMART_MODEL_REPO}/blob/{SMART_MODEL_REVISION}/LICENSE"
)
SMART_MODEL_LICENSE_FILE = "YandexGPT-5-Lite-8B-LICENSE.txt"
MODEL_MANIFEST_FILENAME = "installed-model.json"
MODEL_LATEST_API_URL = f"https://huggingface.co/api/models/{SMART_MODEL_REPO}?blobs=true"


class SmartAssistError(RuntimeError):
    pass


class SmartDownloadCancelled(SmartAssistError):
    pass


@dataclass(frozen=True, slots=True)
class ModelRelease:
    revision: str
    size: int
    sha256: str
    url: str
    filename: str = SMART_MODEL_FILENAME


def smart_data_dir() -> Path:
    override = os.environ.get("BRF_CONVERTER_SMART_DIR")
    if override:
        return Path(override)
    base = os.environ.get("LOCALAPPDATA")
    root = Path(base) if base else Path.home() / "AppData" / "Local"
    return root / "Russian Braille Editor" / "smart"


def model_path() -> Path:
    return smart_data_dir() / SMART_MODEL_FILENAME


def partial_model_path() -> Path:
    return model_path().with_name(SMART_MODEL_FILENAME + ".part")


def server_executable() -> Path:
    return resource_root() / "tools" / "llama" / "llama-server.exe"


def license_file() -> Path:
    return resource_root() / "assets" / SMART_MODEL_LICENSE_FILE


def _sha256(path: Path, cancel_event: threading.Event | None = None) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        while chunk := source.read(8 * 1024 * 1024):
            if cancel_event is not None and cancel_event.is_set():
                raise SmartDownloadCancelled("Проверка файла отменена.")
            digest.update(chunk)
    return digest.hexdigest()


def manifest_path(target: Path | None = None) -> Path:
    return (target or model_path()).with_name(MODEL_MANIFEST_FILENAME)


def installed_model_info(target: Path | None = None) -> ModelRelease | None:
    """Версия установленного файла; старую установку без манифеста узнаём по размеру."""

    target = target or model_path()
    try:
        payload = json.loads(manifest_path(target).read_text("utf-8"))
        revision = str(payload["revision"])
        size = int(payload["size"])
        sha256 = str(payload["sha256"]).lower()
        url = str(payload.get("url") or SMART_MODEL_URL)
        filename = str(payload.get("filename") or SMART_MODEL_FILENAME)
        if len(revision) < 8 or len(sha256) != 64 or size <= 0:
            raise ValueError
        if target.is_file() and target.stat().st_size == size:
            return ModelRelease(revision, size, sha256, url, filename)
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError):
        pass
    try:
        if target.is_file() and target.stat().st_size == SMART_MODEL_SIZE:
            return ModelRelease(
                SMART_MODEL_REVISION, SMART_MODEL_SIZE, SMART_MODEL_SHA256,
                SMART_MODEL_URL,
            )
    except OSError:
        pass
    return None


def _write_manifest(target: Path, release: ModelRelease) -> None:
    path = manifest_path(target)
    temp = path.with_name(path.name + ".tmp")
    temp.write_text(
        json.dumps({
            "revision": release.revision, "size": release.size,
            "sha256": release.sha256, "url": release.url,
            "filename": release.filename,
        }, ensure_ascii=False),
        "utf-8",
    )
    os.replace(temp, path)


def model_is_installed() -> bool:
    return installed_model_info() is not None


def model_ready_error() -> str | None:
    """Короткая причина, почему умный помощник пока недоступен."""

    if not server_executable().is_file():
        return "В комплекте не найден локальный движок умного помощника."
    if not model_is_installed():
        return (
            "Умная модель не установлена. Нажмите «Исправить всю книгу и "
            "создать Брайль» и разрешите скачать модель (около 4,6 ГБ)."
        )
    return None


def download_model(
    destination: Path | None = None,
    *,
    progress: Callable[[int, int], None] | None = None,
    cancel_event: threading.Event | None = None,
    url: str = SMART_MODEL_URL,
    opener: Callable[..., object] = urllib.request.urlopen,
    expected_size: int | None = None,
    expected_sha256: str | None = None,
    revision: str | None = None,
) -> Path:
    """Скачать модель с докачкой и проверить размер и SHA-256.

    Временный файл ``.part`` не считается установленной моделью. После полной
    проверки он атомарно переименовывается. При несовпадении хеша скачанный
    файл удаляется и пользователь получает понятную ошибку.
    """

    target = destination or model_path()
    expected_size = SMART_MODEL_SIZE if expected_size is None else expected_size
    expected_sha256 = (SMART_MODEL_SHA256 if expected_sha256 is None else expected_sha256).lower()
    revision = revision or SMART_MODEL_REVISION
    part = target.with_name(target.name + ".part")
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.is_file():
        try:
            if target.stat().st_size == expected_size and _sha256(target) == expected_sha256:
                if target.name == SMART_MODEL_FILENAME:
                    _write_manifest(
                        target,
                        ModelRelease(revision, expected_size, expected_sha256, url, target.name),
                    )
                if progress:
                    progress(expected_size, expected_size)
                return target
        except SmartDownloadCancelled:
            raise
        target.unlink(missing_ok=True)
    have = part.stat().st_size if part.is_file() else 0
    if have > expected_size:
        part.unlink(missing_ok=True)
        have = 0
    headers = {"User-Agent": "Russian Braille Editor smart model downloader"}
    if have:
        headers["Range"] = f"bytes={have}-"
    try:
        response = opener(urllib.request.Request(url, headers=headers), timeout=120)
    except urllib.error.HTTPError as exc:
        if exc.code == 416 and have:
            part.unlink(missing_ok=True)
            return download_model(
                target, progress=progress, cancel_event=cancel_event,
                url=url, opener=opener, expected_size=expected_size,
                expected_sha256=expected_sha256, revision=revision,
            )
        raise SmartAssistError(
            f"Не удалось начать скачивание модели: сервер ответил {exc.code}."
        ) from exc
    except Exception as exc:
        raise SmartAssistError(f"Не удалось начать скачивание модели: {exc}") from exc
    try:
        status = getattr(response, "status", None) or 200
        mode = "ab" if have and status == 206 else "wb"
        if mode == "wb":
            have = 0
        total = expected_size
        if progress:
            progress(have, total)
        with response, part.open(mode) as out:
            while True:
                if cancel_event is not None and cancel_event.is_set():
                    raise SmartDownloadCancelled(
                        "Скачивание остановлено. При следующем запуске оно продолжится."
                    )
                chunk = response.read(8 * 1024 * 1024)
                if not chunk:
                    break
                out.write(chunk)
                have += len(chunk)
                if have > expected_size:
                    raise SmartAssistError("Сервер прислал файл больше ожидаемого размера.")
                if progress:
                    progress(have, total)
    except SmartAssistError:
        if part.exists() and part.stat().st_size > expected_size:
            part.unlink(missing_ok=True)
        raise
    except Exception as exc:
        raise SmartAssistError(f"Скачивание прервалось: {exc}") from exc
    actual = part.stat().st_size if part.is_file() else 0
    if actual != expected_size:
        raise SmartAssistError(
            f"Модель скачана не полностью: {actual} из {expected_size} байт. "
            "Запустите скачивание ещё раз — оно продолжится с этого места."
        )
    digest = _sha256(part, cancel_event)
    if digest != expected_sha256:
        part.unlink(missing_ok=True)
        raise SmartAssistError(
            "Контрольная сумма модели не совпала с ожидаемой. "
            "Файл удалён; скачайте его ещё раз из официального источника."
        )
    os.replace(part, target)
    if target.name == SMART_MODEL_FILENAME:
        _write_manifest(
            target,
            ModelRelease(revision, expected_size, expected_sha256, url, target.name),
        )
    if progress:
        progress(total, total)
    return target


def remove_model() -> None:
    for path in (model_path(), partial_model_path(), manifest_path()):
        if path.is_file():
            path.unlink()


def parse_latest_model_release(payload: dict, *, filename: str = SMART_MODEL_FILENAME) -> ModelRelease:
    revision = str(payload.get("sha") or "")
    if len(revision) < 8:
        raise SmartAssistError("Официальный источник не сообщил номер версии модели.")
    for item in payload.get("siblings", []):
        if item.get("rfilename") != filename:
            continue
        lfs = item.get("lfs") or {}
        size = int(lfs.get("size") or item.get("size") or 0)
        digest = str(lfs.get("sha256") or "").lower()
        if size <= 0 or len(digest) != 64:
            break
        return ModelRelease(
            revision, size, digest,
            f"https://huggingface.co/{SMART_MODEL_REPO}/resolve/{revision}/{filename}",
            filename,
        )
    raise SmartAssistError("В официальном источнике не найден подходящий файл модели.")


def fetch_latest_model_release(
    *, url: str = MODEL_LATEST_API_URL,
    opener: Callable[..., object] = urllib.request.urlopen,
    timeout: int = 12,
) -> ModelRelease:
    try:
        request = urllib.request.Request(
            url, headers={
                "User-Agent": "Russian Braille Editor model update check",
                "Accept": "application/json",
            },
        )
        with opener(request, timeout=timeout) as response:
            payload = json.loads(response.read().decode("utf-8"))
        return parse_latest_model_release(payload)
    except SmartAssistError:
        raise
    except Exception as exc:
        raise SmartAssistError(f"Не удалось проверить обновление модели: {exc}") from exc


def find_model_update(installed: ModelRelease, latest: ModelRelease) -> ModelRelease | None:
    """Новая версия — только если изменился сам файл, а не оформление репозитория."""

    if latest.size == installed.size and latest.sha256 == installed.sha256:
        return None
    return latest


def check_model_update(
    *, fetched: ModelRelease | None = None,
    opener: Callable[..., object] = urllib.request.urlopen,
) -> ModelRelease | None:
    installed = installed_model_info()
    if installed is None:
        raise SmartAssistError("Установленная модель не найдена.")
    latest = fetched or fetch_latest_model_release(opener=opener)
    return find_model_update(installed, latest)


def install_model_update(
    release: ModelRelease,
    *,
    target: Path | None = None,
    progress: Callable[[int, int], None] | None = None,
    cancel_event: threading.Event | None = None,
    opener: Callable[..., object] = urllib.request.urlopen,
) -> Path:
    """Скачать новую версию в отдельный файл и заменить старую только после проверки."""

    target = target or model_path()
    current = installed_model_info(target)
    if current is not None and current.size == release.size and current.sha256 == release.sha256:
        return target
    update = target.with_name(target.name + ".update.gguf")
    download_model(
        update, progress=progress, cancel_event=cancel_event, url=release.url,
        opener=opener, expected_size=release.size, expected_sha256=release.sha256,
        revision=release.revision,
    )
    # download_model уже записал манифест для update-файла; делаем его основным
    # одновременно и сохраняем новую версию. Старый файл до этого момента цел.
    os.replace(update, target)
    _write_manifest(target, release)
    return target


@dataclass(slots=True)
class SafeCorrection:
    block_index: int
    old: str
    new: str
    old_word: str
    new_word: str


@dataclass(slots=True)
class SmartResult:
    blocks: list[Block]
    corrections: list[SafeCorrection] = field(default_factory=list)
    uncertain: list[int] = field(default_factory=list)


_WORD_RE = re.compile(r"[A-Za-zА-Яа-яЁё]+(?:-[A-Za-zА-Яа-яЁё]+)*")
_DIGIT_RE = re.compile(r"\d")
_PROTECTED_WORDS = {"не", "ни", "же", "ли", "бы", "разве", "неужели"}


def sanitize_model_candidate(original: str, candidate: str) -> str | None:
    """Отсечь явно опасный ответ модели для автоматического применения.

    Для всего текста принимаем разумную языковую правку ИИ (включая имена и
    ссылки), но не допускаем изменения числа отрицаний/частиц, исчезновения
    или подмены самостоятельных чисел и слишком большой переделки абзаца.
    Ничего не «додумываем» удалением слов: опасную правку отклоняем целиком.
    """

    if not candidate or not candidate.strip():
        return None
    ratio = len(candidate) / max(1, len(original))
    if ratio < 0.65 or ratio > 1.6:
        return None
    if "\n\n" in candidate or "\r" in candidate:
        return None
    # Самостоятельные числа и даты должны остаться прежними. Цифры внутри
    # буквенного слова могут быть OCR-ошибкой («Ур111У» → «УрГПУ», «ПР11САДА»
    # → «ПРИСАДА»), поэтому их не блокируем.
    number_re = re.compile(r"(?<![A-Za-zА-Яа-яЁё\d])\d+(?![A-Za-zА-Яа-яЁё\d])")
    if Counter(number_re.findall(original)) != Counter(number_re.findall(candidate)):
        return None
    old_counts = Counter(w.casefold() for w in _WORD_RE.findall(original))
    new_counts = Counter(w.casefold() for w in _WORD_RE.findall(candidate))
    # Нельзя ни добавлять отрицание, ни удалять его: модель уже путала
    # «невидящих» → «не видящих» → «видящих», полностью меняя смысл.
    for word in _PROTECTED_WORDS:
        if new_counts[word] != old_counts[word]:
            return None
    return candidate


def model_candidate_acceptable(original: str, candidate: str) -> bool:
    return sanitize_model_candidate(original, candidate) is not None


def _words_and_gaps(text: str) -> tuple[list[str], list[str]]:
    words = list(_WORD_RE.finditer(text))
    if not words:
        return [], [text]
    gaps = [text[: words[0].start()]]
    gaps.extend(text[a.end():b.start()] for a, b in zip(words, words[1:]))
    gaps.append(text[words[-1].end():])
    return [m.group(0) for m in words], gaps


def safe_correct_block(
    original: str,
    candidate: str,
    spellchecker,
) -> tuple[str, list[tuple[str, str]], bool]:
    """Принять только замены отдельных незнакомых слов; иначе не менять абзац.

    Если модель изменила пунктуацию, пробелы, добавила или удалила слово,
    вернуть исходный текст с отметкой «требует проверки». Так опасная вставка
    частицы «не» или замена ссылки не попадут в книгу.
    """

    old_words, old_gaps = _words_and_gaps(original)
    new_words, new_gaps = _words_and_gaps(candidate)
    if len(old_words) != len(new_words) or old_gaps != new_gaps:
        return original, [], True
    out = original
    changes: list[tuple[str, str]] = []
    # Одинаковое число слов и неизменные разделители позволяют заменять
    # слова по тем же позициям.
    for old_word, new_word in zip(old_words, new_words):
        if old_word == new_word:
            continue
        if old_word.replace("ё", "е") == new_word.replace("ё", "е"):
            # Необязательная нормализация е/ё — не OCR-ошибка и не повод
            # отклонять остальные исправления абзаца.
            continue
        if (
            _DIGIT_RE.search(new_word)
            or not new_word
            or not (old_word.islower() and new_word.islower())
            or old_word[0].isupper() or new_word[0].isupper()
            or old_word.isupper() or new_word.isupper()
            or (
                min(len(old_word), len(new_word)) > 4
                and SequenceMatcher(
                    None, old_word.casefold(), new_word.casefold(), autojunk=False
                ).ratio() < 0.7
            )
        ):
            # Имена, аббревиатуры, правильные слова и замены только е/ё
            # автоматически не трогаем.
            return original, [], True
        changes.append((old_word, new_word))
    if not changes:
        return original, [], False
    # Заменяем только однозначно разрешённые слова в исходной строке.
    matches = list(_WORD_RE.finditer(original))
    pieces: list[str] = []
    last = 0
    for old_word, new_word, match in zip(old_words, new_words, matches):
        if old_word == new_word or old_word.replace("ё", "е") == new_word.replace("ё", "е"):
            continue
        pieces.append(original[last:match.start()])
        pieces.append(new_word)
        last = match.end()
    pieces.append(original[last:])
    out = "".join(pieces)
    return out, changes, False


SMART_SYSTEM_PROMPT = """Ты корректор русского текста, распознанного OCR. Исправляй только явные ошибки распознавания букв внутри слов (например, «глухне» → «глухие», «окормленпп» → «окормлении»), повторяющиеся буквы и лишние пробелы внутри слов. НИКОГДА не добавляй и не удаляй слова, частицы («не», «и», «же» и т. п.), не переставляй слова, не переписывай стиль. Если для осмысленного исправления требуется вставить или удалить целое слово — оставь этот фрагмент без изменений. Сохраняй имена собственные, фамилии, церковные имена, аббревиатуры, числа, номера страниц и ссылки; сомнительные написания оставляй без изменений. Сохраняй написание е/ё как в исходнике: не заменяй «е» на «ё» и обратно. Не меняй знаки препинания, скобки и регистр первой буквы: это делает другая проверка. Исправляй только испорченные слова, а не нормализуй орфографию. Верни СТРОГО JSON {"text":"исправленный текст"} без пояснений."""


@dataclass(frozen=True, slots=True)
class ComputeDevice:
    identifier: str
    name: str
    total_mib: int
    free_mib: int

    @property
    def priority(self) -> int:
        name = self.name.casefold()
        if any(word in name for word in ("llvmpipe", "swiftshader", "basic render")):
            return -1
        if any(word in name for word in ("nvidia", "geforce", "quadro", "tesla", "rtx")):
            return 100
        if any(word in name for word in ("amd", "radeon", "firepro")):
            return 90
        if "intel" in name:
            return 20
        return 40


@dataclass(frozen=True, slots=True)
class ComputePlan:
    device: str | None
    name: str
    gpu_layers: int
    threads: int

    @property
    def description(self) -> str:
        if self.device:
            return (
                f"видеокарта {self.name} ({self.device}), слоёв модели на GPU: "
                f"{self.gpu_layers}, потоков процессора: {self.threads}"
            )
        return f"только процессор, потоков: {self.threads}; подходящая видеокарта не найдена"


_DEVICE_LINE_RE = re.compile(
    r"^\s*(\S+):\s+(.+?)\s+\((\d+)\s+MiB,\s+(\d+)\s+MiB free\)", re.MULTILINE
)


def parse_compute_devices(output: str) -> list[ComputeDevice]:
    return [
        ComputeDevice(match.group(1), match.group(2).strip(), int(match.group(3)), int(match.group(4)))
        for match in _DEVICE_LINE_RE.finditer(output)
    ]


def choose_compute_plan(
    devices: list[ComputeDevice], cpu_count: int | None = None
) -> ComputePlan:
    """Выбрать отдельную видеокарту, если она есть; иначе оставить быстрый CPU."""

    cpus = max(1, int(cpu_count or os.cpu_count() or 4))
    usable = [d for d in devices if d.priority > 0 and d.free_mib >= 512]
    if usable:
        best = max(usable, key=lambda d: (d.priority, d.free_mib))
        # Не занимать все логические потоки: часть нужна интерфейсу и драйверу.
        threads = max(4, min(12, cpus // 2))
        return ComputePlan(best.identifier, best.name, 99, threads)
    return ComputePlan(None, "CPU", 0, min(12, cpus))


def probe_compute_plan() -> ComputePlan:
    """Опросить llama.cpp о доступных ускорителях и выбрать самый быстрый."""

    cpu = os.cpu_count() or 4
    try:
        result = subprocess.run(
            [str(server_executable()), "--list-devices"],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=8, check=False, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        output = (result.stdout or "") + "\n" + (result.stderr or "")
        return choose_compute_plan(parse_compute_devices(output), cpu)
    except Exception:
        return choose_compute_plan([], cpu)


class LocalSmartEngine:
    """Краткоживущий локальный сервер llama.cpp для одного сеанса коррекции."""

    def __init__(self) -> None:
        self.process: subprocess.Popen | None = None
        self.port: int | None = None
        self.plan = choose_compute_plan([], os.cpu_count() or 4)

    def __enter__(self) -> "LocalSmartEngine":
        ready = model_ready_error()
        if ready:
            raise SmartAssistError(ready)
        if not model_file_verified_for_use():
            raise SmartAssistError(
                "Файл модели имеет неверный размер. Удалите его и скачайте снова."
            )
        self.plan = probe_compute_plan()
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            self.port = sock.getsockname()[1]
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        args = [
            str(server_executable()), "-m", str(model_path()),
            "--host", "127.0.0.1", "--port", str(self.port),
            "-ngl", str(self.plan.gpu_layers), "-c", "8192",
            "-t", str(self.plan.threads), "--parallel", "1", "--no-webui",
        ]
        if self.plan.device:
            args.extend(["--device", self.plan.device])
        try:
            self.process = subprocess.Popen(
                args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL, creationflags=flags,
            )
        except OSError as exc:
            raise SmartAssistError(f"Не удалось запустить локальную модель: {exc}") from exc
        deadline = time.monotonic() + 180
        while time.monotonic() < deadline:
            if self.process.poll() is not None:
                raise SmartAssistError("Локальная модель завершилась при запуске.")
            try:
                with urllib.request.urlopen(
                    f"http://127.0.0.1:{self.port}/health", timeout=2
                ) as response:
                    if response.status == 200:
                        return self
            except Exception:
                time.sleep(0.4)
        self.stop()
        raise SmartAssistError("Локальная модель не запустилась за три минуты.")

    def correct(self, text: str, timeout: int = 180) -> str:
        if not self.port:
            raise SmartAssistError("Локальная модель не запущена.")
        body = {
            "model": "local",
            "messages": [
                {"role": "system", "content": SMART_SYSTEM_PROMPT},
                {"role": "user", "content": text},
            ],
            "temperature": 0.0, "top_p": 1.0, "seed": 42,
            "max_tokens": min(4096, max(256, len(text) * 2 + 128)),
            "response_format": {"type": "json_object"}, "stream": False,
        }
        request = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/v1/chat/completions",
            data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                payload = json.loads(response.read().decode("utf-8"))
            return json.loads(payload["choices"][0]["message"]["content"])["text"]
        except Exception as exc:
            raise SmartAssistError(f"Локальная модель не смогла исправить абзац: {exc}") from exc

    def stop(self) -> None:
        process, self.process = self.process, None
        if process is None:
            return
        try:
            process.terminate()
            process.wait(timeout=8)
        except Exception:
            try:
                process.kill()
            except Exception:
                pass

    def __exit__(self, *args) -> None:
        self.stop()


def model_file_verified_for_use() -> bool:
    return model_is_installed()


def improve_blocks(
    blocks: list[Block],
    *,
    spellchecker,
    engine: LocalSmartEngine,
    only_unknown: bool = True,
    full_text: bool = False,
    workers: int = 1,
    cancel_event: threading.Event | None = None,
    progress: Callable[[int, int], None] | None = None,
) -> SmartResult:
    """Исправить только абзацы с незнакомыми словами; опасные изменения отклонить."""

    from .spellcheck import RUSSIAN_WORD_RE

    out = [Block(b.kind, b.text, b.level, list(b.emphasis)) for b in blocks]
    corrections: list[SafeCorrection] = []
    uncertain: list[int] = []
    targets = []
    for i, block in enumerate(blocks):
        if only_unknown:
            has_unknown = any(
                len(w) >= 3 and not w.isupper() and not spellchecker.is_correct(w)
                for w in RUSSIAN_WORD_RE.findall(block.text)
            )
            if not has_unknown:
                continue
        targets.append(i)
    completed = 0

    def correct_one(index: int) -> tuple[int, str | None]:
        try:
            return index, engine.correct(blocks[index].text)
        except SmartAssistError:
            return index, None

    def accept(index: int, candidate: str | None) -> None:
        nonlocal completed
        original = blocks[index].text
        if candidate is None:
            uncertain.append(index)
            return
        fixed: str
        changes: list[tuple[str, str]] = []
        is_uncertain = False
        whole = sanitize_model_candidate(original, candidate) if full_text else None
        if full_text and whole is not None:
            # Режим всего текста: принимаем связную правку ИИ целиком, но
            # только после проверки на новые отрицания и подмену чисел.
            fixed = whole.strip()
            if fixed != original:
                old_words = _WORD_RE.findall(original)
                new_words = _WORD_RE.findall(fixed)
                changes = [
                    (old, new) for old, new in zip(old_words, new_words) if old != new
                ][:200]
        elif full_text:
            # Если опасная правка отклонена — не оставляем абзац совсем без
            # помощи: пробуем принять только одиночные безопасные слова.
            fixed, changes, is_uncertain = safe_correct_block(original, candidate, spellchecker)
        else:
            fixed, changes, is_uncertain = safe_correct_block(original, candidate, spellchecker)
        if is_uncertain:
            uncertain.append(index)
        elif fixed != original:
            out[index] = Block(
                out[index].kind, fixed, out[index].level, []  # смещения стилей изменились
            )
            for old_word, new_word in changes:
                corrections.append(SafeCorrection(index, original, fixed, old_word, new_word))
        completed += 1
        if progress:
            progress(completed, len(targets))

    if workers > 1 and len(targets) > 1:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [pool.submit(correct_one, index) for index in targets]
            for future in as_completed(futures):
                if cancel_event is not None and cancel_event.is_set():
                    for pending in futures:
                        pending.cancel()
                    break
                index, candidate = future.result()
                accept(index, candidate)
    else:
        for index in targets:
            if cancel_event is not None and cancel_event.is_set():
                break
            _, candidate = correct_one(index)
            accept(index, candidate)
    return SmartResult(out, corrections, uncertain)
