"""Ответ сервиса vision на снимок. Сеть заменена исполнителем с готовыми числами: проверяется все, что вокруг."""

import asyncio
import io
import json
import time

import numpy as np
import pytest
from PIL import Image

from model.prepare import decode_image, prepare, softmax
from vision import backends, model

CARD = {"version": "test-1", "classes": ["Стоп", "Уступи дорогу"], "input_size": 32,
        "norm": {"mean": [0.5, 0.5, 0.5], "std": [0.5, 0.25, 0.125]}}


def photo(color=(255, 0, 0), size=(32, 32)) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", size, color).save(buffer, "PNG")
    return buffer.getvalue()


@pytest.fixture
def loaded(monkeypatch):
    seen = []

    def run(images):
        seen.append(images)
        return np.array([[2.0, 0.0]], dtype=np.float32)
    monkeypatch.setitem(model._state, "model", {"run": run, "card": CARD, "backend": "test", "threads": 1})
    return seen


def test_prepare_makes_model_input():
    x = prepare(photo((255, 0, 0)), CARD)
    assert x.shape == (1, 3, 32, 32) and x.dtype == np.float32
    assert x[0, :, 0, 0].tolist() == [1.0, -2.0, -4.0]         # (1 - 0,5) / 0,5; (0 - 0,5) / 0,25; (0 - 0,5) / 0,125


def test_big_photo_is_resized():
    assert decode_image(photo(size=(400, 300))).shape == (32, 32, 3)


def test_bad_photo_is_value_error():
    with pytest.raises(ValueError):
        decode_image(b"not a photo")


def test_softmax_survives_big_numbers():
    chances = softmax(np.array([[1000.0, 1000.0], [0.0, -1000.0]]))
    assert chances.tolist() == [[0.5, 0.5], [1.0, 0.0]]


def test_answer_does_not_depend_on_backend(loaded):
    assert model.predict(photo()) == {
        "label": 0, "label_name": "Стоп", "confidence": 0.8808, "model_version": "test-1",
        "probabilities": {"Стоп": 0.8808, "Уступи дорогу": 0.1192}}
    assert loaded[0].shape == (1, 3, 32, 32)


def test_unknown_backend_is_explained(tmp_path):
    (tmp_path / "net.pt").write_bytes(b"")
    (tmp_path / "net.json").write_text(json.dumps(CARD), encoding="utf-8")
    with pytest.raises(ValueError, match="MODEL_BACKEND=paper"):
        model.load(tmp_path / "net.pt", backend="paper")


# ================================================================ Т4.Б2.2: снимок уходит в общий пакет

class OnePhotoBatcher:
    """Сборщик понарошку: сразу отвечает, что на снимке второй знак."""

    def __init__(self):
        self.seen = []

    async def submit(self, image):
        self.seen.append(image)
        return np.array([0.0, 2.0], dtype=np.float32)


def test_batcher_is_used_when_on(loaded, monkeypatch):
    batcher = OnePhotoBatcher()
    monkeypatch.setitem(model._state, "batcher", batcher)
    answer = asyncio.run(model.classify_async(photo()))
    assert answer["label_name"] == "Уступи дорогу" and answer["confidence"] == 0.8808
    assert batcher.seen[0].shape == (1, 3, 32, 32) and not loaded      # модель напрямую не вызвана


def test_bad_photo_does_not_reach_batcher(loaded, monkeypatch):
    batcher = OnePhotoBatcher()
    monkeypatch.setitem(model._state, "batcher", batcher)
    with pytest.raises(ValueError):
        asyncio.run(model.classify_async(b"not a photo"))
    assert not batcher.seen


def test_without_batcher_model_is_called_directly(loaded):
    assert asyncio.run(model.classify_async(photo())) == model.classify(photo())
    assert len(loaded) == 2


def test_call_cost_does_not_depend_on_batch_size():
    run = backends.WithCallCost(lambda images: images * 2, delay_ms=30)
    for count in (1, 64):
        started = time.perf_counter()
        assert run(np.ones((count, 2))).sum() == count * 4
        assert 0.025 < time.perf_counter() - started < 0.3
