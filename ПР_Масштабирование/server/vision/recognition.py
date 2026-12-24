"""Готовый модуль: распознавание одного снимка для задач Celery (Т3.Б2.4). Менять его не нужно.

Это то, что в Т3.Б2.3 делал ваш воркер (функция handle в vision/worker.py), без очереди: прочитать снимок
из базы, распознать, записать результат. Очередь, воркеры, повторы и статусы теперь – забота Celery
(vision/celery_app.py и vision/tasks.py).

    recognize(frame_id)   ответ модели {"label", "label_name", "confidence", "model_version"};
                          испорченный снимок – ValueError, снимка нет – LookupError
    reports               клиент сервиса отчетов БЕЗ своих повторов: повторяет задача Celery (З3).
                          Вызывайте его так: recognition.reports.build_report(trip_id) – тесты
                          подменяют адрес сервиса отчетов у этого объекта.

Запись результата идемпотентна (ON CONFLICT DO NOTHING, Т3.Б2.3, З6): Celery с acks_late может выполнить
задачу второй раз, и это не ошибка.
"""

import logging
import threading
import time

import vision
from common.clients import ReportsClient
from config import settings
from db import connect
from vision import model

log = logging.getLogger("zhurnal.recognition")

reports = ReportsClient(settings.reports_url, timeout=5.0, attempts=1)

_loading = threading.Lock()


def ensure_model() -> None:
    """Загружает модель при первой задаче. У каждого процесса воркера Celery (--concurrency 2 – два процесса)
    своя копия модели: процессы не делят память."""
    if vision.model_loaded():
        return
    with _loading:
        if not vision.model_loaded():
            vision.load_model(settings.model_path, threads=settings.model_threads, backend=settings.model_backend)
            log.info("модель %s загружена в процессе воркера", vision.model_version())


def load_image(frame_id: int) -> bytes:
    """Файл снимка из таблицы frames. Снимка нет – LookupError."""
    with connect("vision") as conn:
        row = conn.execute("SELECT image FROM frames WHERE id = %s", [frame_id]).fetchone()
    if row is None:
        raise LookupError(f"снимка {frame_id} нет в базе")
    return row["image"]


def save_detection(frame_id: int, result: dict) -> bool:
    """Записывает результат распознавания. True – строка добавлена, False – снимок уже был распознан."""
    with connect("vision") as conn:
        cursor = conn.execute(
            """INSERT INTO detections (frame_id, label, label_name, confidence, model_version)
               VALUES (%s, %s, %s, %s, %s)
               ON CONFLICT (frame_id) DO NOTHING""",
            [frame_id, result["label"], result["label_name"], result["confidence"], result["model_version"]],
        )
        return cursor.rowcount == 1


def recognize(frame_id: int) -> dict:
    """Распознает снимок и записывает результат в detections. Возвращает ответ модели.
    Испорченный снимок – ValueError, снимка нет – LookupError: повторять такие задачи бесполезно."""
    ensure_model()
    image = load_image(frame_id)
    if settings.task_delay:
        time.sleep(settings.task_delay)          # так работала бы большая модель на снимке в полном размере
    result = model.classify(image, frame_id)
    answer = {key: result[key] for key in ("label", "label_name", "confidence", "model_version")}
    if not save_detection(frame_id, answer):
        log.info("снимок %s уже распознан: задача выполнена повторно", frame_id)
    return answer
