"""Потребители событий: отчет и уведомление появляются один раз, даже если событие пришло дважды."""

import pytest
from conftest import STATS, neighbour, query

from common import events
from common.clients import ServiceUnavailable

STREAM = "events:trips"
TRIP = {"id": 12, "car_id": 1, "car_plate": "А001АА42", "status": "finished", "distance_km": 7.5,
        "started_at": "2026-12-23T10:00:00+07:00", "finished_at": "2026-12-23T10:20:00+07:00"}


@pytest.fixture
def event():
    return events.make_event("trip.finished", trip_id=12, car_id=1, car_plate="А001АА42", distance_km=7.5)


@pytest.fixture
def neighbours(monkeypatch):
    import notifications
    import reports
    answers = {"/trips/12": (200, TRIP), "/trips/12/stats": (200, STATS)}
    for client in (reports.trips, reports.vision, notifications.vision):
        neighbour(client, answers, monkeypatch)
    return answers


def test_report_is_built_once(neighbours, event):
    from reports.events import handle_trip_finished
    assert handle_trip_finished(event) is True
    assert handle_trip_finished(event) is False
    rows = query("SELECT * FROM reports.reports")
    assert len(rows) == 1
    assert rows[0]["stop_signs"] == 2
    assert rows[0]["duration_s"] == 1200


def test_report_waits_for_neighbour(neighbours, event):
    from reports.events import handle_trip_finished
    neighbours["/trips/12/stats"] = (503, {})
    with pytest.raises(ServiceUnavailable):
        handle_trip_finished(event)
    assert query("SELECT * FROM reports.processed_events") == []


def test_notification_is_written_once(neighbours, event):
    from notifications.events import handle_trip_finished
    assert handle_trip_finished(event) is True
    assert handle_trip_finished(event) is False
    assert [row["text"] for row in query("SELECT text FROM notifications.notifications")] == [
        "Поездка 12 завершена: 7,5 км, знаков «Стоп» 2"]


def test_failed_event_stays_pending(r, event):
    def broken(fields):
        raise RuntimeError("обработчик упал")

    events.ensure_group(r, STREAM, "reports")
    events.publish(r, STREAM, event)
    events.handle_messages(r, STREAM, "reports", broken, events.read_new(r, STREAM, "reports", "one"))
    assert r.xpending(STREAM, "reports")["pending"] == 1
    events.handle_messages(r, STREAM, "reports", lambda fields: None, events.read_pending(r, STREAM, "reports", "one"))
    assert r.xpending(STREAM, "reports")["pending"] == 0


def test_two_groups_get_the_same_event(r, event):
    events.publish(r, STREAM, event)
    for group in ("reports", "notifications"):
        events.ensure_group(r, STREAM, group)
        assert len(events.read_new(r, STREAM, group, "one")) == 1
