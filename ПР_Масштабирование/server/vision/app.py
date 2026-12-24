"""Сервис vision: приложение. Запуск из папки server:  uvicorn vision.app:app --port 8002

Т3.Б2.4: адреса пакетов снимков (vision/batches.py) отправляют задачи в Celery; выполняют их воркеры Celery
(celery -A vision.celery_app worker) – отдельные процессы из того же образа.

Два служебных адреса (задание З5 Т3.Б1.4):
    GET /health   «процесс жив»: сервис отвечает, даже пока модель загружается
    GET /ready    «готов к работе»: модель загружена; до этого – ответ 503 с причиной

Модель загружается в отдельном потоке (функция load_in_background), поэтому uvicorn начинает принимать запросы
сразу после старта, а не после загрузки модели. Docker узнает о готовности по инструкции HEALTHCHECK
в vision/Dockerfile, которая опрашивает /ready.
"""

import logging
import threading
import time
from contextlib import asynccontextmanager

import kombu.exceptions
import redis
from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse

import vision
from common.service import create_app
from config import settings
from vision import model
from vision.batches import router as batches_router
from vision.batching import Batcher
from vision.model import ModelNotReady
from vision.routes import router

logger = logging.getLogger("zhurnal.vision")

# Как прошла загрузка модели: ошибка (текст) или время загрузки в секундах. Пишет поток загрузки, читает /ready.
startup = {"error": None, "load_seconds": None}


def load_in_background() -> None:
    """Загружает модель и записывает в startup время загрузки или ошибку. Выполняется в отдельном потоке."""
    started = time.perf_counter()
    try:
        vision.load_model(settings.model_path, delay=settings.model_load_delay,
                          threads=settings.model_threads, backend=settings.model_backend,
                          call_delay_ms=settings.model_call_delay_ms)
    except Exception as error:                       # нет файла, сумма не совпала, нет исполнителя
        startup["error"] = f"{type(error).__name__}: {error}"
        logger.error("модель не загружена: %s", startup["error"], extra={"event": "model_failed"})
        return
    startup["load_seconds"] = round(time.perf_counter() - started, 3)
    logger.info("модель %s загружена за %s с, исполнитель %s", vision.model_version(),
                f"{startup['load_seconds']:.2f}".replace(".", ","), settings.model_backend,
                extra={"event": "model_loaded", "load_seconds": startup["load_seconds"]})


@asynccontextmanager
async def lifespan(app):
    # daemon=True: поток не мешает остановить сервис, даже если модель еще грузится
    threading.Thread(target=load_in_background, name="model-loader", daemon=True).start()
    if settings.batch_size > 1:                      # Т4.Б2.2: снимки одновременных запросов идут одним пакетом
        batcher = Batcher(model.run_model, settings.batch_size, settings.batch_wait_ms, settings.batch_adaptive)
        batcher.start()
        model._state["batcher"] = batcher
        yield
        model._state["batcher"] = None
        await batcher.close()
    else:
        yield


app = create_app(
    "vision",
    title="Бортовой журнал: сервис распознавания",
    description="Снимки с камеры и распознавание дорожных знаков нейронной сетью.",
    lifespan=lifespan,
    health_extra=vision.health,
)


@app.get("/ready", tags=["Служебное"], summary="Готов к работе: модель загружена")
async def ready():                                   # async: иначе проверка ждала бы свободного потока за снимками
    if startup["error"]:
        raise HTTPException(status_code=503, detail=f"модель не загружена: {startup['error']}")
    if startup["load_seconds"] is None:              # время записывается последним: загрузка закончена целиком
        raise HTTPException(status_code=503, detail="модель загружается")
    return {"status": "ready", "model_version": vision.model_version(), "load_seconds": startup["load_seconds"]}


if settings.debug_hang:                              # только на проверочном стенде, в эксплуатации адреса нет
    @app.post("/debug/hang", include_in_schema=False)
    async def hang():
        """Зависание понарошку: цикл событий стоит, процесс жив, соединения принимаются, ответов нет."""
        logger.warning("копия зависает по просьбе", extra={"event": "debug_hang"})
        time.sleep(3600)                             # не await asyncio.sleep: ровно эта ошибка здесь и нужна


@app.exception_handler(ModelNotReady)
async def model_not_ready(request: Request, error: ModelNotReady):
    """Снимок пришел раньше, чем загрузилась модель: 503 «попробуйте позже», а не 500 «ошибка в коде» (Т3.Б1.5)."""
    detail = f"модель не загружена: {startup['error']}" if startup["error"] else "модель загружается"
    return JSONResponse(status_code=503, content={"detail": detail})


@app.exception_handler(redis.ConnectionError)
@app.exception_handler(kombu.exceptions.OperationalError)
async def queue_unavailable(request: Request, error: Exception):
    """Redis (брокер Celery) недоступен: пакет нельзя поставить в очередь – 503, как при отказе соседа."""
    return JSONResponse(status_code=503, content={"detail": "очередь задач недоступна", "service": "redis"})


app.include_router(router)
app.include_router(batches_router)
