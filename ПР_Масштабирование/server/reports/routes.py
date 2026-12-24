"""Сервис reports: адреса отчетов. Подключаются в reports/app.py."""

import datetime
from typing import Annotated

from fastapi import APIRouter, HTTPException, Path, Query
from pydantic import BaseModel, Field

import reports
from db import connect

router = APIRouter()

TripId = Annotated[int, Path(ge=1, description="Номер поездки")]
UNCERTAIN = 0.6           # порог сомнительного снимка задает сервис vision; здесь – только для описания поля


class ReportOut(BaseModel):
    trip_id: int
    car_plate: str
    distance_km: float
    duration_s: float = Field(description="Длительность поездки, с")
    frames: int = Field(description="Сколько снимков пришло")
    signs: dict[str, int] = Field(description="Сколько раз встретился каждый знак")
    stop_signs: int = Field(description="Сколько раз встретился знак «Стоп»")
    avg_confidence: float | None = Field(description="Средняя уверенность модели")
    uncertain_frames: int = Field(description=f"Снимков с уверенностью ниже {UNCERTAIN}")
    created_at: datetime.datetime


class DeletedOut(BaseModel):
    deleted: int = Field(description="Сколько отчетов удалено: 1 или 0")


@router.get("/reports/{trip_id}", response_model=ReportOut, tags=["Отчеты"], summary="Отчет по поездке")
def get_report(trip_id: TripId):
    """Готовый отчет отдается без обращения к соседям. Только если отчета нет, сервис спрашивает trips,
    чтобы объяснить почему."""
    with connect("reports") as conn:
        report = conn.execute("SELECT * FROM reports WHERE trip_id = %s", [trip_id]).fetchone()
    if report is not None:
        return report
    trip = reports.trips.get_trip(trip_id)
    if trip is None:
        raise HTTPException(status_code=404, detail=f"Поездки с номером {trip_id} нет")
    status = "еще идет" if trip["status"] == "active" else "завершена без отчета"
    raise HTTPException(status_code=404, detail=f"Отчета по поездке {trip_id} нет: поездка {status}")


@router.post("/reports/{trip_id}", response_model=ReportOut, tags=["Отчеты"], summary="Построить или пересчитать отчет")
def rebuild_report(trip_id: TripId):
    try:
        return reports.build_report(trip_id)
    except LookupError as error:
        raise HTTPException(status_code=404, detail=str(error)) from None
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error)) from None


@router.get("/reports", response_model=list[ReportOut], tags=["Отчеты"], summary="Все отчеты")
def list_reports(
    min_stop_signs: Annotated[int, Query(ge=0, description="Только отчеты, где «Стоп» встретился не реже")] = 0,
):
    with connect("reports") as conn:
        return conn.execute(
            "SELECT * FROM reports WHERE stop_signs >= %s ORDER BY trip_id", [min_stop_signs]
        ).fetchall()


@router.delete("/reports/{trip_id}", response_model=DeletedOut, tags=["Отчеты"],
               summary="Удалить отчет по поездке (для сервиса trips)")
def delete_report(trip_id: TripId):
    return {"deleted": reports.delete_report(trip_id)}
