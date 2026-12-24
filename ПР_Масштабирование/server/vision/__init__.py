"""Сервис vision: снимки с камеры и распознавание знаков на них (порт 8002).

Данные сервиса: таблицы frames и detections в схеме vision. Части: model.py (модель), backends.py (кто считает
сеть), routes.py (адреса), app.py (приложение: загружает модель при старте).

Функции этого файла раньше были интерфейсом модуля, теперь их вызывают только маршруты сервиса:
trip_stats отвечает на GET /trips/{id}/stats, delete_trip_frames – на DELETE /trips/{id}/frames.
Другие сервисы обращаются к ним по сети через VisionClient из common/clients.py.

Запуск из папки server:  uvicorn vision.app:app --port 8002
"""

import time

from db import connect
from vision import metrics, model

__all__ = ["UNCERTAIN", "load_model", "model_loaded", "model_version", "health", "trip_stats",
           "delete_trip_frames"]

UNCERTAIN = 0.6           # снимок с уверенностью модели ниже этого порога считается сомнительным


def load_model(weights_path, delay: float = 0.0, threads: int = 0, backend: str = "torch",
               call_delay_ms: float = 0.0) -> None:
    """Загружает модель и ее паспорт. Вызывается один раз при старте сервиса.
    delay – искусственная задержка, с (настройка MODEL_LOAD_DELAY): так грузилась бы большая модель.
    threads – число потоков (MODEL_THREADS), 0 – по числу процессоров контейнера.
    backend – кто считает сеть: torch или onnx (MODEL_BACKEND).
    call_delay_ms – искусственная цена каждого вызова модели, мс (MODEL_CALL_DELAY_MS, Т4.Б2.2)."""
    started = time.perf_counter()
    if delay:
        time.sleep(delay)
    model.load(weights_path, threads, backend, call_delay_ms)
    metrics.observe_load(time.perf_counter() - started)


def model_loaded() -> bool:
    """Загружена ли модель (для GET /ready)."""
    return model._state["model"] is not None


def health() -> dict:
    """Версия модели, исполнитель, число потоков и наибольший пакет (для GET /health). Модель не загружена – None."""
    loaded, batcher = model._state["model"] or {"card": {}}, model._state["batcher"]
    return {"model_version": loaded["card"].get("version"), "model_backend": loaded.get("backend"),
            "model_threads": loaded.get("threads"), "batch_size": batcher.size if batcher else 1}


def model_version() -> str:
    """Версия загруженной модели, например "signs-cnn-1.0"."""
    return model.current()["card"]["version"]


def trip_stats(trip_id: int) -> dict:
    """Снимки поездки одним словарем:
        frames_count      сколько снимков пришло
        last_sign         название последнего распознанного знака или None
        signs             сколько раз встретился каждый знак: {"Стоп": 2, "Главная дорога": 5}
        avg_confidence    средняя уверенность модели (4 знака после запятой) или None, если снимков нет
        uncertain_frames  сколько снимков с уверенностью ниже UNCERTAIN
    Для поездки без снимков (и для несуществующей поездки) – нули и None: о поездках сервис не знает.
    """
    with connect("vision") as conn:
        totals = conn.execute(
            """SELECT COUNT(*) AS frames_count,
                      ROUND(AVG(d.confidence)::numeric, 4)::float AS avg_confidence,
                      COUNT(*) FILTER (WHERE d.confidence < %s) AS uncertain_frames
               FROM frames f JOIN detections d ON d.frame_id = f.id
               WHERE f.trip_id = %s""", [UNCERTAIN, trip_id]
        ).fetchone()
        rows = conn.execute(
            """SELECT d.label_name, COUNT(*) AS n FROM frames f JOIN detections d ON d.frame_id = f.id
               WHERE f.trip_id = %s GROUP BY d.label, d.label_name ORDER BY d.label""", [trip_id]
        ).fetchall()
        last = conn.execute(
            """SELECT d.label_name FROM frames f JOIN detections d ON d.frame_id = f.id
               WHERE f.trip_id = %s ORDER BY f.id DESC LIMIT 1""", [trip_id]
        ).fetchone()
    return {**totals, "last_sign": last["label_name"] if last else None,
            "signs": {row["label_name"]: row["n"] for row in rows}}


def delete_trip_frames(trip_id: int) -> int:
    """Удаляет снимки поездки и результаты их распознавания. Возвращает число удаленных снимков.
    Результаты распознавания удаляет сама база: внешний ключ detections -> frames остается внутри схемы."""
    with connect("vision") as conn:
        return conn.execute("DELETE FROM frames WHERE trip_id = %s", [trip_id]).rowcount
