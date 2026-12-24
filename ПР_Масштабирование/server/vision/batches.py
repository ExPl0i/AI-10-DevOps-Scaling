"""Сервис vision: пакеты снимков на Celery (Т3.Б2.4, З2). Подключаются в vision/app.py.

    POST /batches?trip_id=5   тело – архив ZIP со снимками PNG или JPEG. Снимки сохраняются в базу,
                              пакет отправляется в Celery аккордом, и сервис сразу отвечает
                              202 Accepted {"batch_id", "status_url", "total"}: работа принята, но еще не сделана
    GET  /batches/{id}        ход пакета: status, total, done, failed, progress (0–100)

Договор с клиентом тот же, что в Т3.Б2.3: поменялось только то, что внутри. Задачи ставит и раздает Celery,
ход пакета берется из хранилища результатов Celery (группа результатов), а итог – из таблицы batches,
куда его записывает итоговая задача finish_batch. Через шлюз: POST /api/batches, GET /api/batches/{id}.
"""

import io
import zipfile
from typing import Annotated

from celery import chord, group
from celery.result import GroupResult
from fastapi import APIRouter, Body, HTTPException, Path, Query, Response
from pydantic import BaseModel, Field

from db import connect
from vision import tasks
from vision.celery_app import app
from vision.routes import trip_or_404

router = APIRouter(tags=["Пакеты"])

MAX_FRAMES = 1000
IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg")

ZipBody = Annotated[bytes, Body(media_type="application/zip", description="Архив ZIP со снимками PNG или JPEG")]


class BatchCreated(BaseModel):
    batch_id: int = Field(description="Номер пакета")
    status_url: str = Field(description="Адрес, по которому клиент спрашивает ход пакета")
    total: int = Field(description="Сколько снимков в пакете")


class BatchOut(BaseModel):
    batch_id: int
    trip_id: int
    status: str = Field(description="queued – ждет воркеров, running – выполняется, done – итог пакета записан")
    total: int = Field(description="Сколько снимков в пакете")
    done: int = Field(description="Сколько распознано")
    failed: int = Field(description="Сколько с ошибкой")
    progress: int = Field(description="Сколько процентов задач завершено, от 0 до 100")


def read_archive(data: bytes) -> list[bytes]:
    """Файлы снимков из архива ZIP по порядку имен. Не архив, нет снимков, больше MAX_FRAMES – ответ 422."""
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise HTTPException(status_code=422, detail="тело запроса – не архив ZIP") from None
    names = sorted(name for name in archive.namelist()
                   if name.lower().endswith(IMAGE_SUFFIXES) and not name.endswith("/"))
    if not names:
        raise HTTPException(status_code=422, detail="в архиве нет снимков PNG или JPEG")
    if len(names) > MAX_FRAMES:
        raise HTTPException(status_code=422, detail=f"в пакете не больше {MAX_FRAMES} снимков, а в архиве {len(names)}")
    return [archive.read(name) for name in names]


# ================================================================ З2. Пакет на Celery

def start_batch(header, batch_id: int, trip_id: int) -> None:
    """Отправляет пакет в Celery: аккорд из группы задач распознавания (header) и итоговой цепочки
    finish_batch | rebuild_report (З5). finish_batch получит список результатов всех снимков; у rebuild_report
    неизменяемая подпись .si(): результат finish_batch ей не передается, только номер поездки."""
    chord(header)(tasks.finish_batch.s(batch_id) | tasks.rebuild_report.si(trip_id))


@router.post("/batches", status_code=202, response_model=BatchCreated, summary="Пакет снимков на распознавание")
def create_batch(trip_id: Annotated[int, Query(ge=1, description="Номер поездки")], archive: ZipBody,
                 response: Response):
    """Снимки с карты памяти камеры после поездки. Поездка может быть и завершенной.

    Порядок важен. Номер группы задач известен до отправки (freeze), поэтому он записывается в строку пакета
    в той же транзакции, что и снимки. Задачи уходят в Celery только после выхода из блока with (COMMIT):
    иначе быстрый воркер возьмет задачу раньше, чем снимок станет виден, и не найдет его."""
    trip_or_404(trip_id)
    images = read_archive(archive)
    with connect("vision") as conn:
        batch_id = conn.execute("INSERT INTO batches (trip_id, total) VALUES (%s, %s) RETURNING id",
                                [trip_id, len(images)]).fetchone()["id"]
        frame_ids = [conn.execute("INSERT INTO frames (trip_id, image, batch_id) VALUES (%s, %s, %s) RETURNING id",
                                  [trip_id, image, batch_id]).fetchone()["id"]
                     for image in images]
        header = group(tasks.recognize_frame.s(frame_id) for frame_id in frame_ids)
        group_result = header.freeze()                 # номера задач и группы – до отправки
        conn.execute("UPDATE batches SET group_id = %s WHERE id = %s", [group_result.id, batch_id])
    group_result.save()                                # группа в хранилище результатов: по ней GET считает ход
    start_batch(header, batch_id, trip_id)
    status_url = f"/api/batches/{batch_id}"
    response.headers["Location"] = status_url
    return {"batch_id": batch_id, "status_url": status_url, "total": len(frame_ids)}


def failed_result(result) -> bool:
    """Задача снимка закончилась ошибкой: результат с полем error (плохой снимок, время) или исключение."""
    return not isinstance(result, dict) or "error" in result


@router.get("/batches/{batch_id}", response_model=BatchOut, summary="Ход пакета")
def get_batch(batch_id: Annotated[int, Path(ge=1, description="Номер пакета")]):
    """Пока пакет идет, ход считается по группе результатов Celery: сколько задач готово и сколько из них
    с ошибкой. Когда итоговая задача записала итог (finished_at), он берется из базы: status done."""
    with connect("vision") as conn:
        row = conn.execute("SELECT trip_id, total, group_id, done, failed, finished_at FROM batches WHERE id = %s",
                           [batch_id]).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail=f"Пакета {batch_id} нет или он уже удален "
                                                    "(пакеты хранятся сутки)")
    total = row["total"]
    if row["finished_at"] is not None:
        status, done, failed = "done", row["done"], row["failed"]
    else:
        saved = GroupResult.restore(row["group_id"], app=app) if row["group_id"] else None
        finished = [result.result for result in saved.results if result.ready()] if saved else []
        failed = sum(1 for result in finished if failed_result(result))
        done = len(finished) - failed
        status = "running" if finished else "queued"
    progress = min(100, (done + failed) * 100 // total) if total else 100
    return {"batch_id": batch_id, "trip_id": row["trip_id"], "status": status, "total": total,
            "done": done, "failed": failed, "progress": progress}
