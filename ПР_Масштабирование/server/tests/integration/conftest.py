"""Тесты с настоящими PostgreSQL и Redis. Адреса берутся из переменных DATABASE_URL и REDIS_URL.

В конвейере базу и Redis запускает раздел services задания integration. На своем компьютере:
    docker compose -f tests/compose.db.yaml up -d --wait
    pytest tests/integration            адреса по умолчанию – порты 15432 и 16379 из compose.db.yaml
    docker compose -f tests/compose.db.yaml down
Перед каждым тестом таблицы и Redis очищаются, поэтому база должна называться zhurnal_test.
"""

import os

os.environ.setdefault("DATABASE_URL", "postgresql://zhurnal:zhurnal_test_pw@127.0.0.1:15432/zhurnal_test")
os.environ.setdefault("REDIS_URL", "redis://127.0.0.1:16379/0")

import httpx
import psycopg
import pytest
import redis
from psycopg.rows import dict_row

from config import settings

STATS = {"frames_count": 3, "last_sign": "Стоп", "signs": {"Стоп": 2, "Главная дорога": 1},
         "avg_confidence": 0.91, "uncertain_frames": 0}
TABLES = ("trips.outbox, trips.idempotency_keys, trips.trips, trips.cars, reports.reports, "
          "reports.processed_events, notifications.notifications, notifications.alerts")


def query(sql: str, params=None) -> list[dict]:
    with psycopg.connect(settings.database_url, row_factory=dict_row, autocommit=True) as conn:
        cursor = conn.execute(sql, params)
        return cursor.fetchall() if cursor.description else []


@pytest.fixture(scope="session")
def tables():
    import db
    if not settings.database_url.endswith("/zhurnal_test"):
        pytest.exit("тесты очищают таблицы: DATABASE_URL должен указывать на базу zhurnal_test", returncode=2)
    db.init_db(settings.database_url)


@pytest.fixture(autouse=True)
def clean(tables):
    query(f"TRUNCATE {TABLES} RESTART IDENTITY CASCADE")


@pytest.fixture
def r():
    client = redis.Redis.from_url(settings.redis_url, decode_responses=True)
    client.flushdb()
    yield client
    client.close()


def neighbour(client, answers: dict, monkeypatch) -> None:
    """Вместо соседнего сервиса – готовые ответы: {адрес: (код, тело)}."""
    def answer(request: httpx.Request) -> httpx.Response:
        status, body = answers.get(request.url.path, (404, {"detail": "нет"}))
        return httpx.Response(status, json=body)

    monkeypatch.setattr(client, "http", httpx.Client(transport=httpx.MockTransport(answer), base_url=client.base_url))
    monkeypatch.setattr(client, "base_delay", 0.001)


@pytest.fixture(scope="session")
def trips_app(tables):
    """Сервис поездок в процессе теста, один на все тесты: пул соединений после закрытия второй раз не открыть."""
    from fastapi.testclient import TestClient

    from trips.app import app
    with TestClient(app) as http:
        yield http


@pytest.fixture
def api(trips_app, r, monkeypatch):
    """Клиент сервиса поездок; сосед vision отвечает STATS на любую из первых поездок."""
    from trips import routes
    neighbour(routes.vision, {f"/trips/{n}/stats": (200, STATS) for n in range(1, 10)}, monkeypatch)
    return trips_app


@pytest.fixture
def new_trip(api):
    car = api.post("/cars", json={"plate": "А001АА42", "model": "Тест"}).json()
    return lambda: api.post("/trips", json={"car_id": car["id"]}).json()
