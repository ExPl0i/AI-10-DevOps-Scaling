"""Модуль vision: загрузка модели и ответ на один снимок (внутренняя часть сервиса, не интерфейс).

Здесь нет ни PyTorch, ни ONNX Runtime. Сеть считает исполнитель (vision/backends.py), снимок готовит
model/prepare.py. Ответ classify одинаков для любого исполнителя и любой версии модели.
"""

import asyncio
import contextlib
import hashlib
import json
import os
import pathlib
import time

import numpy as np
from opentelemetry import trace

from model.prepare import prepare, softmax
from vision import backends, metrics

tracer = trace.get_tracer("zhurnal.vision")

# загруженная модель: {"run": исполнитель, "card": паспорт, "backend": его имя, "threads": число потоков}
# и сборщик пакетов (vision/batching.py), если пакетирование включено
_state = {"model": None, "batcher": None}


class ModelNotReady(RuntimeError):
    """Модель еще не загружена (или не загрузилась). Приложение отвечает на это 503, а не 500 (Т3.Б1.5)."""


class WrongModelFile(RuntimeError):
    """Файл модели не тот, о котором написано в паспорте."""


def available_cpus() -> float:
    """Сколько процессоров доступно контейнеру. Ограничение docker run --cpus 2 ядро Linux хранит в файле
    /sys/fs/cgroup/cpu.max («200000 100000» – 2 процессора); «max» или нет файла – ограничения нет, и тогда
    доступны все ядра компьютера. os.cpu_count() ограничение не учитывает: он видит все ядра."""
    try:
        quota, period = pathlib.Path("/sys/fs/cgroup/cpu.max").read_text().split()
        if quota != "max":
            return int(quota) / int(period)
    except (OSError, ValueError):
        pass
    return float(os.cpu_count() or 1)


def choose_threads(setting: int = 0) -> int:
    """Число потоков модели: setting, если задано (MODEL_THREADS), иначе по процессорам, доступным
    контейнеру, но не меньше одного. Больше потоков, чем процессоров, только мешают друг другу."""
    if setting > 0:
        return setting
    return max(1, int(available_cpus()))


# ================================================================ З4. Проверка файла

def check_file(path: pathlib.Path, card: dict) -> None:
    """Сумма файла должна совпасть с записью sha256 в паспорте, иначе WrongModelFile. У файлов .pt суммы в
    паспорте нет: это заготовки, в выпуск они не попадают."""
    if path.suffix == ".pt":
        return
    expected = card.get("sha256")
    if not expected:
        raise WrongModelFile(f"в паспорте {path.with_suffix('.json').name} нет поля sha256")
    found = hashlib.sha256(path.read_bytes()).hexdigest()
    if found != expected:
        raise WrongModelFile(f"сумма файла {path.name} не совпадает с паспортом: в паспорте {expected[:12]}…, "
                             f"у файла {found[:12]}…")


def load(weights_path, threads: int = 0, backend: str = "torch", call_delay_ms: float = 0.0) -> dict:
    """Файл модели и паспорт (файл .json рядом с ним) -> загруженная модель.

    После загрузки модель один раз считает пустой снимок (прогрев): первое вычисление медленнее следующих,
    и пусть его ждет запуск сервиса, а не первый водитель."""
    path = pathlib.Path(weights_path)
    if not path.is_file():
        raise FileNotFoundError(f"нет файла модели {path}: подключен ли том с моделью?")
    card = json.loads(path.with_suffix(".json").read_text(encoding="utf-8"))
    check_file(path, card)                                 # до загрузки: чужой файл даже не открываем
    threads = choose_threads(threads)
    run = backends.create(backend, path, card, threads)
    if call_delay_ms:
        run = backends.WithCallCost(run, call_delay_ms)
    run(np.zeros((1, 3, card["input_size"], card["input_size"]), dtype=np.float32))
    _state["model"] = {"run": run, "card": card, "backend": backend, "threads": threads}
    return _state["model"]


def current() -> dict:
    """Загруженная модель; если модель не загружена, ошибка с подсказкой."""
    if _state["model"] is None:
        raise ModelNotReady("модель не загружена: vision.load_model() вызывается при старте приложения")
    return _state["model"]


@contextlib.contextmanager
def measured(frame_id: int | None):
    """Участок трассы model.predict (Т4.Б1.5, З2) и метрики одного снимка. Номера frame_id у снимка может еще не
    быть: его дает база, а запись в базу идет после распознавания. Внутри with ответ модели кладут в словарь."""
    started, found = time.perf_counter(), {}
    with tracer.start_as_current_span("model.predict") as span:      # исключение внутри with – участок с ошибкой
        if frame_id is not None:
            span.set_attribute("frame.id", frame_id)
        try:
            yield found
        except ValueError:
            metrics.observe_failure("bad_image")
            raise
        except ModelNotReady:
            metrics.observe_failure("not_ready")
            raise
        span.set_attributes({"model.version": found["model_version"], "prediction.class": found["label_name"],
                             "prediction.confidence": found["confidence"]})
    metrics.observe_prediction(found, time.perf_counter() - started)


def classify(data: bytes, frame_id: int | None = None) -> dict:
    """Байты снимка -> класс знака, уверенность и вероятности всех классов. Один снимок – один вызов модели.
    Так распознает воркер Celery и сервис, у которого пакетирование выключено."""
    with measured(frame_id) as answer:
        answer.update(predict(data))
    return answer


async def classify_async(data: bytes, frame_id: int | None = None) -> dict:
    """То же для сервиса. Пакетирование включено (BATCH_SIZE больше 1) – снимок уходит в общий пакет (Т4.Б2.2).

    Испорченный снимок отбрасывается до пакета: decode_image выполняется здесь, в своем потоке."""
    batcher = _state["batcher"]
    if batcher is None:
        return await asyncio.to_thread(classify, data, frame_id)
    with measured(frame_id) as answer:
        card = current()["card"]
        image = await asyncio.to_thread(prepare, data, card)
        answer.update(make_answer(await batcher.submit(image), card))
    return answer


def run_model(images: np.ndarray) -> np.ndarray:
    """Вызов загруженной модели. Его получает сборщик пакетов: он создается раньше, чем модель загрузится."""
    return current()["run"](images)


def predict(data: bytes) -> dict:
    card = current()["card"]
    return make_answer(run_model(prepare(data, card))[0], card)


def make_answer(logits: np.ndarray, card: dict) -> dict:
    """Строка ответа модели (8 чисел) -> ответ сервиса."""
    classes, p = card["classes"], softmax(logits[None])[0]
    label = int(p.argmax())
    return {"label": label, "label_name": classes[label], "confidence": round(float(p[label]), 4),
            "probabilities": {name: round(float(v), 4) for name, v in zip(classes, p, strict=True)},
            "model_version": card["version"]}
