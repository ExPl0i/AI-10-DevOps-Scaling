"""Удаление поездки и адреса сервиса отчетов: эти тесты написаны в задании З5, чтобы покрытие дошло до порога."""

import pytest
from conftest import neighbour, query


@pytest.fixture
def reports_api(tables, monkeypatch):
    """Сервис отчетов в процессе теста. Потребитель событий выключен: отчет строится запросом POST."""
    from fastapi.testclient import TestClient

    import reports
    from config import settings
    from reports.app import app
    monkeypatch.setattr(settings, "consume_events", False)
    trip = {"id": 5, "car_plate": "А001АА42", "status": "finished", "distance_km": 7.5,
            "started_at": "2026-12-23T10:00:00+07:00", "finished_at": "2026-12-23T10:20:00+07:00"}
    stats = {"frames_count": 3, "last_sign": "Стоп", "signs": {"Стоп": 2}, "avg_confidence": 0.9, "uncertain_frames": 0}
    neighbour(reports.trips, {"/trips/5": (200, trip), "/trips/6": (200, {**trip, "id": 6, "status": "active"})},
              monkeypatch)
    neighbour(reports.vision, {"/trips/5/stats": (200, stats)}, monkeypatch)
    with TestClient(app) as http:
        yield http


def test_report_is_built_and_read(reports_api):
    assert reports_api.post("/reports/5").status_code == 200
    assert reports_api.get("/reports/5").json()["stop_signs"] == 2
    assert [report["trip_id"] for report in reports_api.get("/reports").json()] == [5]
    assert reports_api.get("/reports", params={"min_stop_signs": 3}).json() == []


@pytest.mark.parametrize("trip_id, code", [(6, 409), (7, 404)])
def test_report_cannot_be_built(reports_api, trip_id, code):
    assert reports_api.post(f"/reports/{trip_id}").status_code == code


def test_missing_report_explains_why(reports_api):
    answer = reports_api.get("/reports/6")
    assert answer.status_code == 404
    assert "еще идет" in answer.json()["detail"]


def test_delete_report_twice(reports_api):
    reports_api.post("/reports/5")
    assert reports_api.delete("/reports/5").json() == {"deleted": 1}
    assert reports_api.delete("/reports/5").json() == {"deleted": 0}


def test_delete_trip(api, new_trip, monkeypatch):
    from trips import routes
    trip_id = new_trip()["id"]
    neighbour(routes.vision, {f"/trips/{trip_id}/frames": (200, {"deleted": 3})}, monkeypatch)
    neighbour(routes.reports, {f"/reports/{trip_id}": (200, {"deleted": 1})}, monkeypatch)
    assert api.delete(f"/trips/{trip_id}").status_code == 204
    assert query("SELECT * FROM trips.trips") == []


def test_trip_stays_when_neighbour_is_down(api, new_trip, monkeypatch):
    from trips import routes
    trip_id = new_trip()["id"]
    neighbour(routes.vision, {f"/trips/{trip_id}/frames": (503, {})}, monkeypatch)
    assert api.delete(f"/trips/{trip_id}").status_code == 503
    assert len(query("SELECT * FROM trips.trips")) == 1
