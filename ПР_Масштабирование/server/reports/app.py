"""Сервис reports: приложение. Запуск из папки server:  uvicorn reports.app:app --port 8003

Т3.Б2.5: при старте запускается фоновый потребитель событий (группа reports потока events:trips),
при остановке – останавливается. Настройка CONSUME_EVENTS=false выключает его (тесты запускают
потребителя сами).
"""

from contextlib import asynccontextmanager

from common import events
from common.service import create_app
from config import settings
from reports.events import GROUP, handle_trip_finished
from reports.routes import router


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
    "reports",
    title="Бортовой журнал: сервис отчетов",
    description="Отчеты по завершенным поездкам. Строятся по событию trip.finished из потока events:trips; "
                "данные для отчета – от сервисов trips и vision.",
    lifespan=lifespan,
)
app.include_router(router)
