"""Метрики модели (Т4.Б1.4, З2). Их пишут и сервис vision, и воркер Celery: модель работает в обоих.

    observe_prediction(answer, 0.012)     снимок распознан: ответ модели и длительность, с
    observe_failure("bad_image")          снимок не распознан, причина – одно из REASONS
    observe_batch(12)                     модель вызвана один раз для 12 снимков (Т4.Б2.2)
    observe_load(1.8)                     модель загружена за столько секунд

Ошибку в коде видно по ответам 500. Модель, которая стала хуже распознавать, отвечает кодом 201, и заметить
это можно только по таким метрикам.
"""

from prometheus_client import Counter, Gauge, Histogram

REASONS = ("bad_image", "not_ready", "timeout")      # испорченный снимок; модель не загружена; превышено время

# ================================================================ З2. Метрики модели

CONFIDENCE = Histogram("model_confidence", "Уверенность модели в ответе", ["sign"],
                       buckets=(0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 0.95, 0.99, 1))
SECONDS = Histogram("model_recognition_seconds", "Длительность распознавания одного снимка, с",
                    buckets=(0.001, 0.0025, 0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5))
BATCH = Histogram("model_batch_size", "Сколько снимков было в пакете", buckets=(1, 2, 4, 8, 16, 32, 64, 128, 256))
FAILURES = Counter("model_failures_total", "Снимки, которые распознать не удалось", ["reason"])
LOAD_SECONDS = Gauge("model_load_seconds", "За сколько секунд загрузилась модель")


def observe_prediction(answer: dict, seconds: float) -> None:
    CONFIDENCE.labels(sign=answer["label_name"]).observe(answer["confidence"])
    SECONDS.observe(seconds)


def observe_batch(size: int) -> None:
    """Один вызов модели с пакетом из size снимков (Т4.Б2.2). Среднее – сумма, деленная на число вызовов."""
    BATCH.observe(size)


def observe_failure(reason: str) -> None:
    """Причин мало, и они известны заранее. Текст ошибки меткой быть не может: в нем номера и размеры."""
    if reason not in REASONS:
        raise ValueError(f"неизвестная причина {reason}: бывают {', '.join(REASONS)}")
    FAILURES.labels(reason=reason).inc()


def observe_load(seconds: float) -> None:
    LOAD_SECONDS.set(seconds)


# ================================================================ Повышенная сложность

FRAME_RESULT = Histogram("frame_result_seconds", "От постановки снимка в очередь до результата, с",
                         buckets=(0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, 60, 120, 300))
