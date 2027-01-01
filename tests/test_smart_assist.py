from __future__ import annotations

import hashlib
import io
import threading

import pytest

import brf_converter.smart_assist as smart_assist
from brf_converter.smart_assist import (
    ModelRelease,
    SMART_MODEL_SIZE,
    SmartAssistError,
    SmartDownloadCancelled,
    choose_compute_plan,
    download_model,
    find_model_update,
    install_model_update,
    installed_model_info,
    model_candidate_acceptable,
    parse_compute_devices,
    parse_latest_model_release,
    safe_correct_block,
    sanitize_model_candidate,
)


class _Response:
    def __init__(self, data: bytes, status: int = 200):
        self._io = io.BytesIO(data)
        self.status = status

    def read(self, n: int = -1) -> bytes:
        return self._io.read(n)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


@pytest.fixture
def tiny_model(monkeypatch):
    data = b"model-data-" * 20
    monkeypatch.setattr("brf_converter.smart_assist.SMART_MODEL_SIZE", len(data))
    monkeypatch.setattr(
        "brf_converter.smart_assist.SMART_MODEL_SHA256",
        hashlib.sha256(data).hexdigest(),
    )
    return data


def test_model_download_verifies_and_names_final_only_after_hash(tmp_path, tiny_model):
    target = tmp_path / "model.gguf"
    progress = []
    result = download_model(
        target,
        progress=lambda done, total: progress.append((done, total)),
        opener=lambda request, timeout=0: _Response(tiny_model),
    )
    assert result == target
    assert target.read_bytes() == tiny_model
    assert not (tmp_path / "model.gguf.part").exists()
    assert progress[0][0] == 0 and progress[-1] == (len(tiny_model), len(tiny_model))


def test_model_download_resumes_partial_file(tmp_path, tiny_model):
    target = tmp_path / "model.gguf"
    part = tmp_path / "model.gguf.part"
    half = len(tiny_model) // 2
    part.write_bytes(tiny_model[:half])
    seen = {}

    def opener(request, timeout=0):
        seen["range"] = request.headers.get("Range")
        return _Response(tiny_model[half:], status=206)

    download_model(target, opener=opener)
    assert seen["range"] == f"bytes={half}-"
    assert target.read_bytes() == tiny_model


def test_model_download_rejects_wrong_hash_and_removes_bad_file(tmp_path, tiny_model, monkeypatch):
    monkeypatch.setattr("brf_converter.smart_assist.SMART_MODEL_SHA256", "0" * 64)
    target = tmp_path / "model.gguf"
    with pytest.raises(SmartAssistError, match="Контрольная сумма"):
        download_model(target, opener=lambda request, timeout=0: _Response(tiny_model))
    assert not target.exists()
    assert not (tmp_path / "model.gguf.part").exists()


def test_model_download_keeps_partial_for_resume_on_short_stream(tmp_path, tiny_model):
    target = tmp_path / "model.gguf"
    with pytest.raises(SmartAssistError, match="не полностью"):
        download_model(
            target, opener=lambda request, timeout=0: _Response(tiny_model[:-1])
        )
    assert not target.exists()
    assert (tmp_path / "model.gguf.part").read_bytes() == tiny_model[:-1]


def test_model_download_honours_cancellation(tmp_path, tiny_model):
    event = threading.Event()

    class CancellingResponse(_Response):
        def read(self, n=-1):
            event.set()
            return super().read(n)

    with pytest.raises(SmartDownloadCancelled):
        download_model(
            tmp_path / "model.gguf",
            cancel_event=event,
            opener=lambda request, timeout=0: CancellingResponse(tiny_model),
        )
    assert not (tmp_path / "model.gguf").exists()
    assert (tmp_path / "model.gguf.part").exists()


class _Checker:
    def __init__(self, known: set[str]):
        self.known = known

    def is_correct(self, word: str) -> bool:
        return word.casefold() in self.known


def test_safe_correct_accepts_only_changed_unknown_lowercase_words():
    checker = _Checker({"свои", "окормлении", "ее", "тифлопсихологи", "оказывают", "и"})
    old = "Есть своп особенности в окормленпп, ее оказывают тпфлопспхологп и п другие."
    new = "Есть свои особенности в окормлении, её оказывают тифлопсихологи и и другие."
    fixed, changes, uncertain = safe_correct_block(old, new, checker)
    assert not uncertain
    assert "свои" in fixed and "окормлении" in fixed and "тифлопсихологи" in fixed
    assert "ее" in fixed  # необязательную замену е→ё не навязываем
    assert ("своп", "свои") in changes


def test_safe_correct_rejects_paragraph_if_model_adds_or_removes_a_word():
    checker = _Checker(set())
    old = "Многое из того, что глухне смогли узнать."
    new = "Многое из того, что глухие не смогли узнать."
    fixed, changes, uncertain = safe_correct_block(old, new, checker)
    assert fixed == old and changes == [] and uncertain


def test_safe_correct_rejects_changed_punctuation_or_proper_name():
    checker = _Checker(set())
    old = "Иоанна (Крестьянкнна) и другие."
    assert safe_correct_block(old, "Иоанна (Крестьянкина) и другие.", checker) == (
        old, [], True,
    )
    assert safe_correct_block(old, old.replace(".", "!"), checker)[0] == old


def test_whole_text_sanitizer_rejects_changed_particles_and_keeps_safe_fix():
    old = "Многое из того, что глухне смогли сами узнать, нуждается в разъяснении."
    bad = "Многое из того, что глухие не смогли сами узнать, нуждается в разъяснении."
    assert sanitize_model_candidate(old, bad) is None
    good = "Многое из того, что глухие смогли сами узнать, нуждается в разъяснении."
    assert model_candidate_acceptable(old, good)
    # Раздельное «не видящих» вместо «невидящих» не должно удаляться:
    # иначе смысл переворачивается на противоположный.
    assert sanitize_model_candidate(
        "школа для невидящих детей", "школа для не видящих детей"
    ) is None
    assert sanitize_model_candidate(old, old.replace("разъяснении", "разъяснении 2")) is None
    assert sanitize_model_candidate("Ур111У", "УрГПУ") == "УрГПУ"


def test_latest_release_metadata_and_same_file_is_not_an_update():
    payload = {
        "sha": "a" * 40,
        "siblings": [{
            "rfilename": "YandexGPT-5-Lite-8B-instruct-Q4_K_M.gguf",
            "size": 123, "lfs": {"size": 123, "sha256": "b" * 64},
        }],
    }
    latest = parse_latest_model_release(payload)
    assert latest.revision == "a" * 40
    assert latest.size == 123 and latest.sha256 == "b" * 64
    assert "resolve/" + "a" * 40 + "/" in latest.url
    # Изменилось только описание репозитория — скачивать модель заново не надо.
    renamed = ModelRelease("c" * 40, latest.size, latest.sha256, "https://example.invalid")
    assert find_model_update(latest, renamed) is None
    newer = ModelRelease("c" * 40, 124, "c" * 64, "https://example.invalid")
    assert find_model_update(latest, newer) == newer


def test_update_downloads_separately_keeps_old_until_verified_and_remembers_version(tmp_path):
    old = ModelRelease("1" * 40, 9, hashlib.sha256(b"old-model").hexdigest(), "https://old")
    new_bytes = b"new-model-content"
    new = ModelRelease("2" * 40, len(new_bytes), hashlib.sha256(new_bytes).hexdigest(), "https://new")
    target = tmp_path / "model.gguf"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(b"old-model")
    smart_assist._write_manifest(target, old)
    old_was_present_during_download = []

    class CheckingResponse(_Response):
        def read(self, n=-1):
            old_was_present_during_download.append(target.read_bytes() == b"old-model")
            return super().read(n)

    install_model_update(
        new, target=target, opener=lambda request, timeout=0: CheckingResponse(new_bytes)
    )
    assert all(old_was_present_during_download)
    assert target.read_bytes() == new_bytes
    assert installed_model_info(target) == new
    assert not (tmp_path / "model.gguf.update.gguf").exists()
    assert (tmp_path / smart_assist.MODEL_MANIFEST_FILENAME).exists()


def test_failed_update_verification_keeps_old_model_and_manifest(tmp_path):
    old = ModelRelease("1" * 40, 9, hashlib.sha256(b"old-model").hexdigest(), "https://old")
    new = ModelRelease("2" * 40, 9, "0" * 64, "https://new")
    target = tmp_path / "model.gguf"
    target.write_bytes(b"old-model")
    smart_assist._write_manifest(target, old)
    with pytest.raises(SmartAssistError, match="Контрольная сумма"):
        install_model_update(
            new, target=target, opener=lambda request, timeout=0: _Response(b"new-model")
        )
    assert target.read_bytes() == b"old-model"
    assert installed_model_info(target) == old
    assert not (tmp_path / "model.gguf.update.gguf").exists()


def test_compute_probe_prefers_discrete_nvidia_over_larger_integrated_intel():
    devices = parse_compute_devices(
        "Available devices:\n"
        "  Vulkan0: Intel(R) RaptorLake-S Mobile Graphics Controller (16185 MiB, 15417 MiB free)\n"
        "  Vulkan1: NVIDIA GeForce RTX 5070 Laptop GPU (7891 MiB, 7123 MiB free)\n"
    )
    assert [d.identifier for d in devices] == ["Vulkan0", "Vulkan1"]
    plan = choose_compute_plan(devices, 24)
    assert plan.device == "Vulkan1"
    assert plan.gpu_layers == 99 and plan.threads == 12
    assert "RTX 5070" in plan.description
    assert choose_compute_plan([], 4).device is None
    software = parse_compute_devices("Vulkan0: llvmpipe (32768 MiB, 30000 MiB free)")
    assert choose_compute_plan(software, 8).device is None
