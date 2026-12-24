"""Сервис notifications: адреса уведомлений. Подключаются в notifications/app.py."""

import datetime
import logging
from typing import Annotated, Literal

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field

from db import connect

logger = logging.getLogger("zhurnal.notifications")

router = APIRouter()


class NotificationOut(BaseModel):
    id: int
    kind: Literal["trip", "alert"] = "trip"
    trip_id: int | None = None                      # у оповещения о сбое поездки нет
    car_plate: str = ""
    text: str
    created_at: datetime.datetime


@router.get("/notifications", response_model=list[NotificationOut], tags=["Уведомления"], summary="Уведомления")
def list_notifications(
    trip_id: Annotated[int | None, Query(ge=1, description="Только уведомления этой поездки")] = None,
    kind: Annotated[Literal["trip", "alert"], Query(description="trip – о поездках, alert – о сбоях")] = "trip",
):
    with connect("notifications") as conn:
        if kind == "alert":
            return conn.execute("SELECT id, 'alert' AS kind, text, created_at FROM alerts ORDER BY id").fetchall()
        if trip_id is None:
            return conn.execute("SELECT * FROM notifications ORDER BY id").fetchall()
        return conn.execute("SELECT * FROM notifications WHERE trip_id = %s ORDER BY id", [trip_id]).fetchall()


# ================================================================ Оповещения Alertmanager (Т4.Б1.4)

class Alert(BaseModel):
    status: Literal["firing", "resolved"]
    labels: dict[str, str]
    annotations: dict[str, str] = {}
    starts_at: datetime.datetime = Field(alias="startsAt")
    fingerprint: str


class AlertMessage(BaseModel):
    """Сообщение Alertmanager. Полей в нем больше, лишние пропускаются."""
    alerts: list[Alert]


@router.post("/alerts", status_code=204, tags=["Служебное"], summary="Принять оповещения Alertmanager")
def receive_alerts(message: AlertMessage) -> None:
    """Адреса /alerts нет в таблице шлюза: снаружи прислать поддельное оповещение нельзя."""
    with connect("notifications") as conn:
        for alert in message.alerts:
            name = alert.labels.get("alertname", "без имени")
            summary = alert.annotations.get("summary", "")
            text = f"{'Сбой' if alert.status == 'firing' else 'Восстановлено'}: {name}. {summary}".strip()
            conn.execute("""INSERT INTO alerts (fingerprint, started_at, status, text) VALUES (%s, %s, %s, %s)
                            ON CONFLICT (fingerprint, started_at, status) DO NOTHING""",
                         [alert.fingerprint, alert.starts_at, alert.status, text])
            logger.warning(text, extra={"event": "alert", "alertname": name, "status": alert.status})
