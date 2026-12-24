"""Сервис trips: адреса автомобилей и поездок. Подключаются в trips/app.py.

Соседи вызываются по сети (таблица «Взаимодействие и отказы» в ЗАДАНИЯ.md):
    vision   GET /trips/{id}/stats   тайм-аут 2 с, 2 попытки; если недоступен – frames_count и last_sign = null
    Redis    поток events:trips      событие trip.finished при завершении поездки (Т3.Б2.5, З1); отчет по нему
                                     строит reports, уведомление – notifications. Сам trips их больше не вызывает
    vision, reports  DELETE ...      тайм-аут 5 с, 3 попытки; если недоступен – ответ 503, поездка не удаляется
"""

import datetime
import json
import logging
from typing import Annotated

from fastapi import APIRouter, Header, HTTPException, Path, Query, Response
from pydantic import BaseModel, Field

from common import events
from common.clients import ReportsClient, ServiceUnavailable, VisionClient
from config import settings
from trips import TRIP_COLUMNS, connect, get_trip, outbox

router = APIRouter()
logger = logging.getLogger("zhurnal.trips")

vision = VisionClient(settings.vision_url, timeout=2.0, attempts=2, balance=True)
reports = ReportsClient(settings.reports_url, timeout=5.0, attempts=3)     # только DELETE отчета
# Клиент Redis для событий (Т3.Б2.5). Соединение открывается при первой команде, а не при импорте.
redis_events = events.redis_client(settings.redis_url, timeout=1.0)

TripId = Annotated[int, Path(ge=1, description="Номер поездки")]


class CarIn(BaseModel):
    plate: str = Field(min_length=1, max_length=12, description="Государственный номер, например А123ВС42")
    model: str = Field(default="", max_length=60, description="Марка и модель")


class CarOut(CarIn):
    id: int
    created_at: datetime.datetime


class TripIn(BaseModel):
    car_id: int = Field(ge=1, description="Номер автомобиля")
    note: str = Field(default="", max_length=200, description="Комментарий")


class FinishIn(BaseModel):
    distance_km: float = Field(gt=0, le=2000, description="Пройденное расстояние, км")


class TripOut(BaseModel):
    id: int
    car_id: int
    car_plate: str = Field(description="Номер автомобиля (новое поле Т3.Б1.2: совместимое изменение контракта)")
    status: str = Field(description="active – идет, finished – завершена")
    started_at: datetime.datetime
    finished_at: datetime.datetime | None
    distance_km: float | None
    note: str
    frames_count: int | None = Field(description="Сколько снимков пришло; null, если сервис vision недоступен")
    last_sign: str | None = Field(description="Последний распознанный знак")


def with_frames(trip: dict) -> dict:
    """Поездка и сведения о ее снимках от сервиса vision. Если vision не ответил, поездка все равно отдается."""
    try:
        stats = vision.trip_stats(trip["id"])
    except ServiceUnavailable as error:
        logger.warning("поездка %s без сведений о снимках: %s", trip["id"], error,
                       extra={"event": "frames_unknown", "trip_id": trip["id"]})
        return {**trip, "frames_count": None, "last_sign": None}
    return {**trip, "frames_count": stats["frames_count"], "last_sign": stats["last_sign"]}


def trip_or_404(trip_id: int) -> dict:
    trip = get_trip(trip_id)
    if trip is None:
        raise HTTPException(status_code=404, detail=f"Поездки с номером {trip_id} нет")
    return trip


# ================================================================ Служебное

@router.get("/ready", tags=["Служебное"], summary="Готов к работе: база отвечает")
def ready():
    try:
        with connect(timeout=2.0) as conn:            # из пула: ждать свободного соединения не дольше 2 с
            conn.execute("SELECT 1")
    except Exception as error:                      # база недоступна или роль не настроена
        raise HTTPException(status_code=503, detail=f"база недоступна: {type(error).__name__}") from None
    return {"status": "ready"}


# ================================================================ Автомобили

@router.post("/cars", status_code=201, response_model=CarOut, tags=["Автомобили"], summary="Добавить автомобиль")
def create_car(car: CarIn):
    with connect() as conn:
        row = conn.execute(
            """INSERT INTO cars (plate, model) VALUES (%(plate)s, %(model)s)
               ON CONFLICT (plate) DO NOTHING RETURNING *""", car.model_dump()
        ).fetchone()
    if row is None:
        raise HTTPException(status_code=409, detail=f"Автомобиль с номером {car.plate} уже есть")
    return row


@router.get("/cars", response_model=list[CarOut], tags=["Автомобили"], summary="Список автомобилей")
def list_cars():
    with connect() as conn:
        return conn.execute("SELECT * FROM cars ORDER BY id").fetchall()


# ================================================================ Поездки

class SameKey(Exception):
    """Поездку с этим ключом идемпотентности уже создал другой запрос."""


@router.post("/trips", status_code=201, response_model=TripOut, tags=["Поездки"], summary="Начать поездку",
             responses={200: {"description": "Повтор с тем же Idempotency-Key: поездка уже создана"}})
def create_trip(
    trip: TripIn,
    response: Response,
    idempotency_key: Annotated[
        str | None, Header(min_length=1, max_length=64, description="Ключ идемпотентности: повтор не создает дубликат")
    ] = None,
):
    fingerprint = json.dumps(trip.model_dump(), sort_keys=True, ensure_ascii=False)
    if idempotency_key is not None:
        existing = trip_by_key(idempotency_key, fingerprint)
        if existing is not None:
            response.status_code = 200
            return existing
    try:
        with connect() as conn:
            if conn.execute("SELECT 1 FROM cars WHERE id = %s", [trip.car_id]).fetchone() is None:
                raise HTTPException(status_code=404, detail=f"Автомобиля с номером {trip.car_id} нет")
            row = conn.execute(
                "INSERT INTO trips (car_id, note) VALUES (%(car_id)s, %(note)s) RETURNING id", trip.model_dump()
            ).fetchone()
            if idempotency_key is not None:
                saved = conn.execute(
                    """INSERT INTO idempotency_keys (key, trip_id, fingerprint) VALUES (%s, %s, %s)
                       ON CONFLICT (key) DO NOTHING""", [idempotency_key, row["id"], fingerprint]).rowcount
                if not saved:                  # одновременный запрос с тем же ключом успел раньше
                    raise SameKey              # исключение внутри with – ROLLBACK: наша поездка не сохранится
    except SameKey:
        response.status_code = 200
        return trip_by_key(idempotency_key, fingerprint)
    return {**get_trip(row["id"]), "frames_count": 0, "last_sign": None}     # у новой поездки снимков нет


def trip_by_key(key: str, fingerprint: str) -> dict | None:
    with connect() as conn:
        found = conn.execute("SELECT trip_id, fingerprint FROM idempotency_keys WHERE key = %s", [key]).fetchone()
    if found is None:
        return None
    if found["fingerprint"] != fingerprint:
        raise HTTPException(status_code=422, detail="Ключ Idempotency-Key уже использован для другого запроса")
    return with_frames(get_trip(found["trip_id"]))


@router.get("/trips", response_model=list[TripOut], tags=["Поездки"], summary="Список поездок")
def list_trips(
    car_id: Annotated[int | None, Query(ge=1, description="Только поездки этого автомобиля")] = None,
    status: Annotated[str | None, Query(pattern="^(active|finished)$", description="active или finished")] = None,
):
    conditions, params = ["TRUE"], {}
    if car_id is not None:
        conditions.append("t.car_id = %(car_id)s")
        params["car_id"] = car_id
    if status is not None:
        conditions.append("t.status = %(status)s")
        params["status"] = status
    with connect() as conn:
        rows = conn.execute(f"""SELECT {TRIP_COLUMNS} FROM trips t JOIN cars c ON c.id = t.car_id
                                WHERE {' AND '.join(conditions)} ORDER BY t.id""", params).fetchall()
    return [with_frames(row) for row in rows]      # соединение с базой уже закрыто: идем в vision


@router.get("/trips/{trip_id}", response_model=TripOut, tags=["Поездки"], summary="Поездка по номеру")
def read_trip(trip_id: TripId):
    return with_frames(trip_or_404(trip_id))


@router.post("/trips/{trip_id}/finish", response_model=TripOut, tags=["Поездки"], summary="Завершить поездку")
def finish_trip(trip_id: TripId, body: FinishIn):
    """Завершает поездку и сообщает об этом событием trip.finished в поток events:trips (З1).
    Кто построит отчет и отправит уведомление, сервис поездок не знает и не ждет: подписчики
    reports и notifications прочитают событие сами (согласованность в конечном счете)."""
    trip = trip_or_404(trip_id)
    if trip["status"] == "finished":
        raise HTTPException(status_code=409, detail=f"Поездка {trip_id} уже завершена")
    with connect() as conn:
        # AND status = 'active': из двух одновременных запросов поездку завершит только один,
        # и событие тоже будет одно
        row = conn.execute("""UPDATE trips SET status = 'finished', finished_at = now(), distance_km = %s
                              WHERE id = %s AND status = 'active' RETURNING finished_at""",
                           [body.distance_km, trip_id]).fetchone()
        if row is None:
            raise HTTPException(status_code=409, detail=f"Поездка {trip_id} уже завершена")
        event = events.make_event("trip.finished", trip_id=trip_id, car_id=trip["car_id"],
                                  car_plate=trip["car_plate"], distance_km=body.distance_km,
                                  finished_at=row["finished_at"])
        # Повышенная сложность: событие – в исходящий ящик той же транзакцией, что и UPDATE.
        outbox.save(conn, events.TRIPS_STREAM, event)
    # Транзакция подтверждена (COMMIT в конце with): поездка завершена, событие ждет в ящике.
    # Отправляем сразу; Redis недоступен – отправит фоновый перенос, когда Redis вернется.
    # Решение основного задания З1 без ящика было бы таким:
    #     try:
    #         events.publish(redis_events, events.TRIPS_STREAM, event)
    #     except redis.RedisError as error:
    #         logger.warning("поездка %s завершена, событие не отправлено: %s", trip_id, error)
    outbox.try_relay(redis_events)
    logger.info("поездка %s завершена", trip_id,
                extra={"event": "trip_finished", "trip_id": trip_id, "distance_km": body.distance_km})
    return with_frames(get_trip(trip_id))


@router.delete("/trips/{trip_id}", status_code=204, tags=["Поездки"], summary="Удалить поездку")
def delete_trip(trip_id: TripId):
    """Сначала снимки (vision) и отчет (reports), потом сама поездка. Если сосед недоступен – ответ 503,
    поездка остается, и удаление можно повторить: DELETE идемпотентен."""
    trip_or_404(trip_id)
    vision.delete_trip_frames(trip_id)
    reports.delete_report(trip_id)
    with connect() as conn:
        conn.execute("DELETE FROM trips WHERE id = %s", [trip_id])
    return Response(status_code=204)
