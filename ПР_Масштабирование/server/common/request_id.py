"""Сквозной идентификатор запроса X-Request-ID – задание З6.

Один запрос клиента проходит через несколько сервисов: шлюз → trips → vision. Чтобы найти его следы
в журналах всех трех, у запроса есть идентификатор – 32 шестнадцатеричных знака (uuid4().hex).

1. Промежуточный обработчик (middleware) берет идентификатор из заголовка X-Request-ID входящего запроса,
   а если заголовка нет – создает новый. Так поступает и шлюз, и каждый сервис.
2. Идентификатор кладется в переменную контекста current_request_id: ее видит код этого запроса,
   и только этого, даже когда сервер обрабатывает много запросов одновременно.
3. Клиенты из clients.py добавляют заголовок X-Request-ID к каждому вызову соседнего сервиса.
4. Ответ получает тот же заголовок, а журнал – запись о запросе (common/logs.py, Т4.Б1.3, З3).
"""

import logging
import time
import uuid
from contextvars import ContextVar

from fastapi import FastAPI, Request

REQUEST_ID_HEADER = "X-Request-ID"

current_request_id: ContextVar[str | None] = ContextVar("request_id", default=None)


def new_request_id() -> str:
    return uuid.uuid4().hex


def valid(request_id: str | None) -> bool:
    """Чужой идентификатор принимается, если он не пустой, не длиннее 64 знаков и состоит из букв, цифр и «-»."""
    return bool(request_id) and len(request_id) <= 64 and all(c.isascii() and (c.isalnum() or c == "-")
                                                              for c in request_id)


def install(app: FastAPI, service: str) -> None:
    """Подключает к приложению обработку X-Request-ID и строку журнала на каждый запрос."""
    from common.logs import write_access  # здесь, а не в начале файла: logs.py сам читает этот модуль
    from common.metrics import record_request
    logger = logging.getLogger(f"zhurnal.{service}")

    @app.middleware("http")
    async def request_id_middleware(request: Request, call_next):
        incoming = request.headers.get(REQUEST_ID_HEADER)
        request_id = incoming if valid(incoming) else new_request_id()
        token = current_request_id.set(request_id)
        started = time.perf_counter()
        status = 500                             # исключение, которое никто не поймал, клиент увидит как 500
        try:
            response = await call_next(request)
            status = response.status_code
        finally:
            # запись – до reset: после него контекст запроса пуст, и request_id в журнал не попадет
            seconds = time.perf_counter() - started
            write_access(logger, request, status, seconds)
            record_request(request, status, seconds)             # метрики (common/metrics.py, Т4.Б1.4)
            current_request_id.reset(token)
        response.headers[REQUEST_ID_HEADER] = request_id
        return response
