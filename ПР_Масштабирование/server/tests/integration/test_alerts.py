"""Прием оповещений Alertmanager: сообщение записывается один раз, поездки и сбои не смешиваются."""

import pytest
from conftest import query

ALERT = {"status": "firing", "labels": {"alertname": "BudgetBurnFast", "project": "zhurnal_prod"},
         "annotations": {"summary": "Стенд zhurnal_prod: 30 % запросов закончились ошибкой"},
         "startsAt": "2026-12-23T10:00:00Z", "endsAt": "0001-01-01T00:00:00Z", "fingerprint": "5f2a"}


@pytest.fixture
def notifications():
    from fastapi.testclient import TestClient

    from notifications.app import app
    return TestClient(app)          # без with: потребитель событий здесь не нужен


def send(notifications, **changes):
    message = {"version": "4", "receiver": "prod", "alerts": [ALERT | changes]}
    assert notifications.post("/alerts", json=message).status_code == 204


def test_repeated_alert_is_stored_once(notifications):
    send(notifications)
    send(notifications)                                       # напоминание Alertmanager о том же сбое
    send(notifications, status="resolved")
    texts = [one["text"] for one in notifications.get("/notifications?kind=alert").json()]
    assert len(texts) == 2
    assert texts[0].startswith("Сбой: BudgetBurnFast. Стенд zhurnal_prod")
    assert texts[1].startswith("Восстановлено: BudgetBurnFast")


def test_trips_and_alerts_are_separate(notifications):
    query("INSERT INTO notifications.notifications (event_id, trip_id, car_plate, text) "
          "VALUES (gen_random_uuid(), 12, 'А001АА42', 'Поездка 12')")
    send(notifications)
    trips = notifications.get("/notifications").json()
    assert [one["trip_id"] for one in trips] == [12]
    assert [one["trip_id"] for one in notifications.get("/notifications?trip_id=12").json()] == [12]
    assert [one["kind"] for one in notifications.get("/notifications?kind=alert").json()] == ["alert"]


def test_wrong_message_is_rejected(notifications):
    assert notifications.post("/alerts", json={"alerts": [{"status": "unknown"}]}).status_code == 422
    assert query("SELECT * FROM notifications.alerts") == []
