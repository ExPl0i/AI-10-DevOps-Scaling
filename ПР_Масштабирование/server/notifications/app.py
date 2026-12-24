"""Сервис notifications: приложение. Запуск из папки server:  uvicorn notifications.app:app --port 8004

При старте запускается фоновый потребитель событий (группа notifications потока events:trips),
при остановке – останавливается. CONSUME_EVENTS=false выключает его.
"""

from contextlib import asynccontextmanager

from common import events
from common.service import create_app
from config import settings
from notifications.events import GROUP, handle_trip_finished
from notifications.routes import router


@asynccontextmanager
async def lifespan(app):
    consumer = None
    if settings.consume_events:
        consumer = events.start_consumer(
            events.redis_client(settings.redis_url), events.TRIPS_STREAM, GROUP, handle_trip_finished,
            consumer=settings.consumer_name or None,
            claim_idle_ms=int(settings.events_claim_idle * 1000), retry_every=settings.events_retry_every)
    yield
    if consumer is not None:
        thread, stop = consumer
        stop.set()
        thread.join(timeout=5)


app = create_app(
    "notifications",
    title="Бортовой журнал: сервис уведомлений",
    description="Уведомления о завершенных поездках по событию trip.finished из потока events:trips.",
    lifespan=lifespan,
)
app.include_router(router)
