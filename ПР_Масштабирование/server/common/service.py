"""Готовый модуль: сборка приложения FastAPI для сервиса. Менять его не нужно.

    from common.service import create_app
    app = create_app("trips", title="Сервис поездок", description="...")
    app.include_router(router)

create_app делает то, что одинаково у всех сервисов:
    журнал         записи JSON в стандартный вывод (common/logs.py), подробность – LOG_LEVEL
    X-Request-ID   обработка сквозного идентификатора (request_id.install, задание З6)
    ответ 503      исключение ServiceUnavailable в любом маршруте превращается в ответ
                   503 {"detail": "сервис vision недоступен", "service": "vision"}
    трассировка    участок на каждый запрос, вызов соседа и запрос к базе (common/tracing.py, Т4.Б1.5)
    GET /metrics   метрики процесса для Prometheus (common/metrics.py, Т4.Б1.4)
    GET /health    «процесс жив»: {"status": "ok", "service": "trips", "version": "номер коммита", ...}
    X-Instance     заголовок каждого ответа – имя копии сервиса (имя компьютера контейнера, его задает Docker):
                   по нему видно, какая из нескольких копий ответила (Т3.Б1.5, З5); если ответ уже несет
                   X-Instance соседа (шлюз передал его дальше), заголовок не перезаписывается
"""

import logging
import socket

from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

from common import request_id
from common.clients import ServiceUnavailable
from common.logs import setup_logging
from common.metrics import APP_INFO
from common.tracing import setup_tracing
from config import settings

VERSION = "2.5.0"
INSTANCE_HEADER = "X-Instance"
INSTANCE = socket.gethostname()      # в контейнере – первые 12 знаков номера контейнера


def create_app(service: str, *, title: str, description: str, lifespan=None, health_extra=None) -> FastAPI:
    """Приложение сервиса service. health_extra – функция, которая добавляет поля в ответ /health."""
    setup_logging(service)
    logger = logging.getLogger(f"zhurnal.{service}")
    logger.info("сервис %s запускается", service, extra={"event": "service_started"})
    app = FastAPI(title=title, version=VERSION, description=description, lifespan=lifespan)
    request_id.install(app, service)
    APP_INFO.labels(version=settings.version).set(1)

    @app.middleware("http")
    async def instance_header(request: Request, call_next):
        response = await call_next(request)
        # шлюз передает клиенту X-Instance сервиса, который на самом деле ответил: тогда свой не ставится
        response.headers.setdefault(INSTANCE_HEADER, INSTANCE)
        return response

    @app.exception_handler(ServiceUnavailable)
    async def service_unavailable(request: Request, error: ServiceUnavailable):
        logger.warning("%s %s: %s", request.method, request.url.path, error,
                       extra={"event": "neighbour_unavailable", "neighbour": error.service})
        return JSONResponse(status_code=503, content={"detail": error.detail, "service": error.service})

    @app.get("/metrics", include_in_schema=False)
    def metrics() -> Response:
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

    @app.get("/health", tags=["Служебное"], summary="Процесс жив")
    def health() -> dict:
        return {"status": "ok", "service": service, "version": settings.version,
                **(health_extra() if health_extra else {})}

    setup_tracing(service, app)

    return app
