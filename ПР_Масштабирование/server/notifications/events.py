"""Сервис notifications: обработчик событий потока events:trips (Т3.Б2.5, З3).

Группа потребителей notifications – вторая группа того же потока. Группы независимы: каждая получает
каждое событие и подтверждает его сама, у каждой свой список неподтвержденных.
"""

import logging

import notifications
from db import connect

logger = logging.getLogger("zhurnal.notifications.events")

GROUP = "notifications"           # группа потребителей сервиса уведомлений


def notification_text(trip_id: int, distance_km, stop_signs: int) -> str:
    """«Поездка 12 завершена: 7,5 км, знаков «Стоп» 2»."""
    return f"Поездка {trip_id} завершена: {notifications.km(distance_km)} км, знаков «Стоп» {stop_signs}"


def handle_trip_finished(event: dict) -> bool:
    """Записывает уведомление по событию trip.finished. Возвращает True, если уведомление записано
    этим вызовом, и False для повтора и событий другого типа.

    Идемпотентность – уникальный столбец event_id в самой таблице notifications: второй INSERT того же
    события ничего не вставит (ON CONFLICT DO NOTHING). Расстояние и номер автомобиля – из события,
    число знаков «Стоп» – у vision. vision недоступен – исключение, событие придет еще раз."""
    if event.get("type") != "trip.finished":
        return False
    trip_id = int(event["trip_id"])
    stats = notifications.vision.trip_stats(trip_id)
    stop_signs = stats["signs"].get(notifications.STOP, 0)
    with connect("notifications") as conn:
        inserted = conn.execute(
            """INSERT INTO notifications (event_id, trip_id, car_plate, text) VALUES (%s, %s, %s, %s)
               ON CONFLICT (event_id) DO NOTHING""",
            [event["event_id"], trip_id, event.get("car_plate", ""),
             notification_text(trip_id, event["distance_km"], stop_signs)]).rowcount
    if not inserted:
        logger.info("событие %s уже обработано: повтор пропущен", event["event_id"])
    return bool(inserted)
