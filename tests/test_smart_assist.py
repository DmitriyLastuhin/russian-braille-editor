from __future__ import annotations

import hashlib
import io
import threading

import pytest

from brf_converter.smart_assist import (
    SMART_MODEL_SIZE,
    SmartAssistError,
    SmartDownloadCancelled,
    download_model,
    model_candidate_acceptable,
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


def test_whole_text_sanitizer_removes_invented_particle_but_keeps_word_fix():
    old = "Многое из того, что глухне смогли сами узнать, нуждается в разъяснении."
    bad = "Многое из того, что глухие не смогли сами узнать, нуждается в разъяснении."
    cleaned = sanitize_model_candidate(old, bad)
    assert cleaned == "Многое из того, что глухие смогли сами узнать, нуждается в разъяснении."
    assert model_candidate_acceptable(old, cleaned)
    assert sanitize_model_candidate(old, old.replace("разъяснении", "разъяснении 2")) is None
