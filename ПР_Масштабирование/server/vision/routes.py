"""Сервис vision: адреса распознавания и снимков. Подключаются в vision/app.py.

Сосед вызывается по сети: trips GET /trips/{id} (тайм-аут 2 с, 2 попытки) – принимать ли снимок.
Если trips недоступен, снимок не принимается: ответ 503 {"detail": "сервис trips недоступен", ...}.

Т3.Б2.2, З4: POST /classify – сопрограмма (async def). Камера присылает кадры в полном размере
(4000 × 3000 точек): разобрать такой файл, уменьшить и прогнать через сеть – десятки миллисекунд работы
процессора на кадр. В цикле событий это время стоят все остальные запросы, даже /health. Поэтому
вычисление выполняется в отдельном потоке: asyncio.to_thread(...) в vision/model.py. Pillow и исполнитель модели
отпускают глобальную блокировку интерпретатора на время своей работы, так что поток здесь действительно помогает.
Остальные адреса – обычные функции (def): их FastAPI сам выполняет в пуле потоков.
"""

import datetime
import logging
from typing import Annotated

from anyio import from_thread
from fastapi import APIRouter, Body, HTTPException, Path, Response
from opentelemetry import trace
from pydantic import BaseModel, Field

import vision
from common.clients import TripsClient
from config import settings
from db import connect
from vision import model

router = APIRouter()
logger = logging.getLogger("zhurnal.vision")

trips = TripsClient(settings.trips_url, timeout=2.0, attempts=2)

TripId = Annotated[int, Path(ge=1, description="Номер поездки")]
FrameId = Annotated[int, Path(ge=1, description="Номер снимка")]
PngBody = Annotated[bytes, Body(media_type="image/png", description="Файл снимка PNG или JPEG")]


class ClassifyOut(BaseModel):
    label: int = Field(description="Номер класса знака")
    label_name: str = Field(description="Название знака")
    confidence: float = Field(description="Вероятность ответа модели")
    probabilities: dict[str, float] = Field(description="Вероятности всех восьми знаков")
    model_version: str


class FrameOut(BaseModel):
    id: int
    trip_id: int
    taken_at: datetime.datetime
    label: int
    label_name: str
    confidence: float
    model_version: str


class StatsOut(BaseModel):
    frames_count: int = Field(description="Сколько снимков пришло")
    last_sign: str | None = Field(description="Последний распознанный знак")
    signs: dict[str, int] = Field(description="Сколько раз встретился каждый знак")
    avg_confidence: float | None = Field(description="Средняя уверенность модели")
    uncertain_frames: int = Field(description=f"Снимков с уверенностью ниже {vision.UNCERTAIN}")


class DeletedOut(BaseModel):
    deleted: int = Field(description="Сколько записей удалено")


FRAME_COLUMNS = """f.id, f.trip_id, f.taken_at, d.label, d.label_name, d.confidence, d.model_version"""


async def classify_or_422(image: bytes) -> dict:
    try:
        return await model.classify_async(image)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from None


def trip_or_404(trip_id: int) -> dict:
    """Поездка от сервиса trips или ответ 404. Если trips недоступен – исключение ServiceUnavailable, ответ 503."""
    trip = trips.get_trip(trip_id)
    if trip is None:
        raise HTTPException(status_code=404, detail=f"Поездки с номером {trip_id} нет")
    return trip


def find_repeat(trip_id: int, image: bytes) -> int | None:
    """Номер снимка этой поездки с точно таким же файлом или None. При плохой связи камера шлет снимок дважды."""
    with connect("vision") as conn:
        same = conn.execute("SELECT id FROM frames WHERE trip_id = %s AND image = %s ORDER BY id LIMIT 1",
                            [trip_id, image]).fetchone()
    return same["id"] if same else None


@router.get("/model", tags=["Распознавание"], summary="Паспорт модели")
def model_card() -> dict:
    return model.current()["card"]


@router.post("/classify", response_model=ClassifyOut, tags=["Распознавание"], summary="Распознать снимок")
async def classify_image(image: PngBody):
    """Распознает знак на снимке, ничего не сохраняя. Вычисление – в отдельном потоке: цикл событий
    тем временем отвечает на другие запросы (З4)."""
    return await classify_or_422(image)


@router.post("/trips/{trip_id}/frames", status_code=201, response_model=FrameOut, tags=["Снимки"],
             summary="Снимок с камеры во время поездки")
def add_frame(trip_id: TripId, image: PngBody):
    """Сохраняет снимок и результат распознавания. О поездке спрашивает сервис trips."""
    trip = trip_or_404(trip_id)
    if trip["status"] != "active":
        raise HTTPException(status_code=409, detail=f"Поездка {trip_id} завершена, снимки не принимаются")
    repeat_of = find_repeat(trip_id, image)
    if repeat_of is not None:
        logger.warning("поездка %s: снимок повторяет снимок %s", trip_id, repeat_of,
                       extra={"event": "frame_repeated", "trip_id": trip_id, "repeat_of": repeat_of})
    # эта функция выполняется в пуле потоков, а пакеты собирает цикл событий: просим его распознать и ждем ответа
    result = from_thread.run(classify_or_422, image)

    with connect("vision") as conn:
        frame = conn.execute(
            "INSERT INTO frames (trip_id, image) VALUES (%s, %s) RETURNING id, trip_id, taken_at", [trip_id, image]
        ).fetchone()
        conn.execute(
            """INSERT INTO detections (frame_id, label, label_name, confidence, model_version)
               VALUES (%s, %s, %s, %s, %s)""",
            [frame["id"], result["label"], result["label_name"], result["confidence"], result["model_version"]],
        )
    # участок model.predict уже закончен, изменить его нельзя: номер снимка получает участок всего запроса
    trace.get_current_span().set_attribute("frame.id", frame["id"])
    return {**frame, **{key: result[key] for key in ("label", "label_name", "confidence", "model_version")}}


@router.get("/trips/{trip_id}/frames", response_model=list[FrameOut], tags=["Снимки"], summary="Снимки поездки")
def list_frames(trip_id: TripId):
    trip_or_404(trip_id)
    with connect("vision") as conn:
        return conn.execute(
            f"""SELECT {FRAME_COLUMNS} FROM frames f JOIN detections d ON d.frame_id = f.id
                WHERE f.trip_id = %s ORDER BY f.id""", [trip_id]
        ).fetchall()


@router.get("/trips/{trip_id}/stats", response_model=StatsOut, tags=["Снимки"],
            summary="Сводка по снимкам поездки (для сервисов trips и reports)")
def trip_stats(trip_id: TripId):
    """Бывшая функция интерфейса vision.trip_stats. О поездках сервис не знает: для поездки без снимков – нули."""
    return vision.trip_stats(trip_id)


@router.delete("/trips/{trip_id}/frames", response_model=DeletedOut, tags=["Снимки"],
               summary="Удалить снимки поездки (для сервиса trips)")
def delete_frames(trip_id: TripId):
    """Идемпотентный запрос: повтор удаляет 0 снимков и ничего не портит."""
    return {"deleted": vision.delete_trip_frames(trip_id)}


def frame_or_404(conn, frame_id: int) -> dict:
    frame = conn.execute(
        f"SELECT {FRAME_COLUMNS}, f.image FROM frames f JOIN detections d ON d.frame_id = f.id WHERE f.id = %s",
        [frame_id],
    ).fetchone()
    if frame is None:
        raise HTTPException(status_code=404, detail=f"Снимка с номером {frame_id} нет")
    return frame


@router.get("/frames/{frame_id}", response_model=FrameOut, tags=["Снимки"], summary="Снимок по номеру")
def get_frame(frame_id: FrameId):
    with connect("vision") as conn:
        return frame_or_404(conn, frame_id)


@router.get("/frames/{frame_id}/image", tags=["Снимки"], summary="Файл снимка",
            response_class=Response, responses={200: {"content": {"image/png": {}}}})
def get_frame_image(frame_id: FrameId):
    with connect("vision") as conn:
        return Response(content=frame_or_404(conn, frame_id)["image"], media_type="image/png")
