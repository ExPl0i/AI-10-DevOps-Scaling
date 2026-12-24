"""Исполнители модели: кто считает сеть. Какой из них нужен, говорит настройка MODEL_BACKEND.

У всех исполнителей один интерфейс, поэтому остальной код не знает, кто из них работает:
    run = create("onnx", путь к файлу, паспорт, число потоков)
    logits = run(images)          images – float32 (сколько угодно, 3, 32, 32), logits – float32 (столько же, 8)

Библиотека импортируется внутри своего исполнителя: в образе есть только та, которая нужна.
"""

import pathlib
import threading
import time

import numpy as np


class TorchBackend:
    """PyTorch и файл весов .pt. Готовый исполнитель."""

    def __init__(self, path: pathlib.Path, card: dict, threads: int):
        import torch

        from model.network import load_net
        torch.set_num_threads(threads)
        self.torch, self.net = torch, load_net(path, card)

    def __call__(self, images: np.ndarray) -> np.ndarray:
        with self.torch.inference_mode():
            return self.net(self.torch.from_numpy(images)).numpy()


# ================================================================ З3. Исполнитель ONNX Runtime

class OnnxBackend:
    """ONNX Runtime и файл .onnx. Ни PyTorch, ни описание сети не нужны: сеть записана в самом файле."""

    def __init__(self, path: pathlib.Path, card: dict, threads: int):
        import onnxruntime
        options = onnxruntime.SessionOptions()
        options.intra_op_num_threads = threads
        self.session = onnxruntime.InferenceSession(str(path), options, providers=["CPUExecutionProvider"])

    def __call__(self, images: np.ndarray) -> np.ndarray:
        return self.session.run(["logits"], {"images": images})[0]


BACKENDS = {"torch": TorchBackend, "onnx": OnnxBackend}


def create(name: str, path: pathlib.Path, card: dict, threads: int):
    if name not in BACKENDS:
        raise ValueError(f"MODEL_BACKEND={name}: такого исполнителя нет, есть {', '.join(BACKENDS)}")
    return BACKENDS[name](path, card, threads)


class WithCallCost:
    """Исполнитель, у которого каждый вызов стоит еще delay_ms, сколько бы снимков в нем ни было (Т4.Б2.2).
    Так ведет себя видеокарта: переслать данные и запустить вычисление долго, а сам пакет считается быстро.
    Видеокарта одна, поэтому вызовы идут по очереди. Включается настройкой MODEL_CALL_DELAY_MS."""

    def __init__(self, run, delay_ms: float):
        self.run, self.delay, self.lock = run, delay_ms / 1000, threading.Lock()

    def __call__(self, images: np.ndarray) -> np.ndarray:
        with self.lock:
            time.sleep(self.delay)
            return self.run(images)
