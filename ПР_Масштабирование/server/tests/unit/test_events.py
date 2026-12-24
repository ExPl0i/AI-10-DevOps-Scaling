"""Событие и текст уведомления: функции без сети и без базы."""

import datetime

import pytest

from common.events import make_event
from notifications import km
from notifications.events import notification_text


def test_event_fields_are_strings():
    finished = datetime.datetime(2026, 12, 23, 10, 0, tzinfo=datetime.timezone.utc)
    event = make_event("trip.finished", trip_id=5, distance_km=7.5, finished_at=finished, note=None)
    assert event["type"] == "trip.finished"
    assert event["trip_id"] == "5"
    assert event["finished_at"] == "2026-12-23T10:00:00+00:00"
    assert "note" not in event
    assert all(isinstance(value, str) for value in event.values())


def test_event_ids_differ():
    assert make_event("trip.finished")["event_id"] != make_event("trip.finished")["event_id"]


@pytest.mark.parametrize("value, text", [(7.5, "7,5"), (12.0, "12"), ("0.25", "0,25")])
def test_km(value, text):
    assert km(value) == text


def test_notification_text():
    assert notification_text(12, "7.5", 2) == "Поездка 12 завершена: 7,5 км, знаков «Стоп» 2"
