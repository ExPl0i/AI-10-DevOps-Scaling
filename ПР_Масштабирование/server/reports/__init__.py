"""Сервис reports: отчеты по завершенным поездкам (порт 8003).

Данные сервиса: таблицы reports и processed_events в схеме reports. Части: routes.py (адреса /reports),
events.py (обработчик события trip.finished, Т3.Б2.5), app.py (приложение и фоновый потребитель событий).

С Т3.Б2.5 сервис поездок не вызывает reports: отчет строится по событию trip.finished из потока
events:trips (группа потребителей reports). POST /reports/{id} остается для ручного пересчета.

Отчет собирается из ответов двух соседей по сети: trips GET /trips/{id} (номер автомобиля, время,
расстояние) и vision GET /trips/{id}/stats (снимки и знаки). Тайм-аут 5 с, 3 попытки; если сосед
недоступен – исключение ServiceUnavailable, отчет не сохраняется, маршрут отвечает 503.
Номер автомобиля и расстояние хранятся в отчете копией: готовый отчет показывается и без сервиса поездок.

Запуск из папки server:  uvicorn reports.app:app --port 8003
"""

import datetime

from psycopg.types.json import Jsonb

from common.clients import TripsClient, VisionClient
from config import settings
from db import connect

STOP = "Стоп"             # знак, который отчет считает отдельно (поле stop_signs)

trips = TripsClient(settings.trips_url, timeout=5.0, attempts=3)
vision = VisionClient(settings.vision_url, timeout=5.0, attempts=3, balance=True)


def collect_report(trip_id: int) -> dict:
    """Собирает отчет по завершенной поездке из ответов соседей по сети, ничего не сохраняя.
    LookupError – поездки нет; ValueError – поездка еще идет; ServiceUnavailable – сосед не ответил."""
    trip = trips.get_trip(trip_id)
    if trip is None:
        raise LookupError(f"Поездки с номером {trip_id} нет")
    if trip["status"] != "finished":
        raise ValueError(f"Поездка {trip_id} еще идет, отчет строится после завершения")
    stats = vision.trip_stats(trip_id)
    # по сети даты приходят строками в формате ISO 8601: "2026-11-27T10:15:00.123+03:00"
    started = datetime.datetime.fromisoformat(trip["started_at"])
    finished = datetime.datetime.fromisoformat(trip["finished_at"])
    return {
        "trip_id": trip_id,
        "car_plate": trip["car_plate"],
        "distance_km": trip["distance_km"],
        "duration_s": (finished - started).total_seconds(),
        "frames": stats["frames_count"],
        "signs": Jsonb(stats["signs"]),
        "stop_signs": stats["signs"].get(STOP, 0),
        "avg_confidence": stats["avg_confidence"],
        "uncertain_frames": stats["uncertain_frames"],
    }


def save_report(conn, report: dict) -> dict:
    """Сохраняет отчет в транзакции conn (соединение в схеме reports): новый или поверх старого."""
    return conn.execute(
        """INSERT INTO reports (trip_id, car_plate, distance_km, duration_s, frames, signs, stop_signs,
                                avg_confidence, uncertain_frames)
           VALUES (%(trip_id)s, %(car_plate)s, %(distance_km)s, %(duration_s)s, %(frames)s, %(signs)s,
                   %(stop_signs)s, %(avg_confidence)s, %(uncertain_frames)s)
           ON CONFLICT (trip_id) DO UPDATE SET frames = EXCLUDED.frames, signs = EXCLUDED.signs,
                   stop_signs = EXCLUDED.stop_signs, avg_confidence = EXCLUDED.avg_confidence,
                   uncertain_frames = EXCLUDED.uncertain_frames, created_at = now()
           RETURNING *""", report
    ).fetchone()


def build_report(trip_id: int) -> dict:
    """Строит или перестраивает отчет и возвращает его (POST /reports/{id}). Сначала сеть, потом база:
    соединение с базой не держится открытым, пока идут запросы к соседям."""
    report = collect_report(trip_id)
    with connect("reports") as conn:
        return save_report(conn, report)


def delete_report(trip_id: int) -> int:
    """Удаляет отчет по поездке. Возвращает 1, если отчет был, иначе 0."""
    with connect("reports") as conn:
        return conn.execute("DELETE FROM reports WHERE trip_id = %s", [trip_id]).rowcount
