"""Сервис trips: приложение. Запуск из папки server:  uvicorn trips.app:app --port 8001

Т3.Б2.2, З3: при старте открывается пул соединений с базой, при остановке – закрывается (lifespan).
Т3.Б2.5, повышенная сложность: при старте запускается фоновый перенос исходящего ящика в поток событий.
"""

from contextlib import asynccontextmanager

import trips
from common.service import create_app
from trips import outbox
from trips.routes import redis_events, router


@asynccontextmanager
async def lifespan(app):
    trips.open_pool()
    thread, stop = outbox.start_relay(redis_events)
    yield
    stop.set()
    thread.join(timeout=5)
    trips.close_pool()


app = create_app(
    "trips",
    title="Бортовой журнал: сервис поездок",
    description="Автомобили и поездки. Снимки поездки знает сервис vision, отчеты – сервис reports.",
    lifespan=lifespan,
)
app.include_router(router)
