"""Готовая программа: замер скорости модели внутри контейнера, без сети и базы (Т3.Б1.4).

Запускается в контейнере образа vision, а не на компьютере: так скорость меряется при тех же ограничениях
процессора, что у сервиса.
    docker compose exec vision python -m vision.bench

Исполнитель, файл модели и число потоков – из настроек MODEL_BACKEND, MODEL_PATH, MODEL_THREADS. Программа
считает один снимок 200 раз и пакет из 256 снимков 20 раз и печатает медиану времени.
"""

import statistics
import time

import numpy as np

from config import settings
from vision import model


def median_ms(run, count: int, repeats: int) -> float:
    images = np.random.default_rng(0).random((count, 3, 32, 32), dtype=np.float32)
    times = []
    for number in range(repeats + 3):                      # первые три вычисления – прогрев
        started = time.perf_counter()
        run(images)
        if number >= 3:
            times.append(time.perf_counter() - started)
    return statistics.median(times) * 1000


def main() -> None:
    loaded = model.load(settings.model_path, settings.model_threads, settings.model_backend)
    cpus = f"{model.available_cpus():.1f}".replace(".", ",")
    print(f"исполнитель: {loaded['backend']}; процессоров у контейнера: {cpus}; потоков: {loaded['threads']}")
    print(f"один снимок: {median_ms(loaded['run'], 1, 200):.2f} мс; "
          f"пакет из 256 снимков: {median_ms(loaded['run'], 256, 20):.0f} мс".replace(".", ","))


if __name__ == "__main__":
    main()
