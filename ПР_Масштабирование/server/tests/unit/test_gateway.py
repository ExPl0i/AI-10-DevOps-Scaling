"""Шлюз без соседей: таблица адресов, страница поездки, ответы на неизвестный адрес и на отказ сервиса."""

import httpx
import pytest
from fastapi.testclient import TestClient

from gateway import app as gateway

TRIP = {"id": 5, "status": "finished"}


@pytest.mark.parametrize("path, service, target", [
    ("/api/trips/5", "trips", "/trips/5"),
    ("/api/cars", "trips", "/cars"),
    ("/api/trips/5/report", "reports", "/reports/5"),
    ("/api/trips/5/frames", "vision", "/trips/5/frames"),
    ("/api/batches/7", "vision", "/batches/7"),
    ("/api/notifications", "notifications", "/notifications"),
])
def test_find_route(path, service, target):
    assert gateway.find_route(path) == (service, target)


def test_unknown_route():
    assert gateway.find_route("/api/drivers") is None


def test_recognition_gets_more_time():
    assert gateway.timeout_for("/trips/5/frames") == gateway.SLOW_TIMEOUT
    assert gateway.timeout_for("/trips/5") < gateway.SLOW_TIMEOUT


@pytest.fixture
def client(monkeypatch):
    """Шлюз, у которого вместо сервисов функция answer: она получает запрос и возвращает ответ соседа."""
    answers = {}

    def answer(request: httpx.Request) -> httpx.Response:
        status, body = answers.get(request.url.path, (404, {"detail": "нет"}))
        return httpx.Response(status, json=body)

    for service in gateway.clients.values():
        monkeypatch.setattr(service, "http", httpx.AsyncClient(transport=httpx.MockTransport(answer),
                                                               base_url="http://neighbour"))
        monkeypatch.setattr(service, "replicas", None)
        monkeypatch.setattr(service, "base_delay", 0.001)
    http = TestClient(gateway.app)
    http.answers = answers
    return http


def test_proxy_passes_answer(client):
    client.answers["/trips/5"] = (200, TRIP)
    answer = client.get("/api/trips/5")
    assert answer.status_code == 200
    assert answer.json() == TRIP


def test_unknown_address_is_404(client):
    assert client.get("/api/drivers").status_code == 404


def test_page_without_report(client):
    client.answers.update({"/trips/5": (200, TRIP), "/trips/5/frames": (200, [])})
    assert client.get("/api/trips/5/page").json() == {"trip": TRIP, "frames": [], "report": None, "unavailable": []}


def test_page_when_reports_is_down(client):
    client.answers.update({"/trips/5": (200, TRIP), "/trips/5/frames": (200, []), "/reports/5": (503, {})})
    page = client.get("/api/trips/5/page").json()
    assert page["trip"] == TRIP
    assert page["unavailable"] == ["reports"]


def test_request_id_is_kept(client):
    client.answers["/trips/5"] = (200, TRIP)
    assert client.get("/api/trips/5", headers={"X-Request-ID": "abc-1"}).headers["X-Request-ID"] == "abc-1"


def test_bad_request_id_is_replaced(client):
    client.answers["/trips/5"] = (200, TRIP)
    assert client.get("/api/trips/5", headers={"X-Request-ID": "a b"}).headers["X-Request-ID"] != "a b"
