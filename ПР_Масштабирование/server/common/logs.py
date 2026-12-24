"""Журнал сервисов: каждая запись – одна строка JSON (Т4.Б1.3).

    setup_logging("trips")
    logger.info("поездка %s завершена", 5, extra={"event": "trip_finished", "trip_id": 5})

В стандартный вывод контейнера попадет одна строка (здесь она разбита для чтения):
    {"time": "2026-12-23T06:52:38.101Z", "level": "INFO", "service": "trips", "version": "91bf39e…",
     "request_id": "4f1c…", "trace_id": "4bf9…", "logger": "zhurnal.trips", "event": "trip_finished",
     "message": "поездка 5 завершена", "trip_id": 5}

Дальше строку читает сборщик Alloy и отправляет в хранилище Loki.
"""

import datetime
import json
import logging
import sys
import zlib

from opentelemetry import trace

from common.request_id import current_request_id
from config import settings

# Поля, которые есть у любой записи logging. Все остальные добавил программист через extra={...}
# (color_message добавляет uvicorn: тот же текст с цветом для терминала)
STANDARD = set(vars(logging.makeLogRecord({}))) | {"message", "asctime", "taskName", "color_message"}

SECRET_HEADERS = {"authorization", "cookie", "x-api-key"}
HIDDEN = "***"
QUIET_PATHS = {"/health", "/ready", "/metrics"}      # их каждые 5–10 секунд спрашивают Docker и Prometheus


# ================================================================ З1. Запись журнала – строка JSON

class JsonFormatter(logging.Formatter):
    """Превращает запись logging в строку JSON.

    Обязательные поля: time (UTC), level, service, version, logger, message, event, request_id, trace_id.
    event – короткое имя события для поиска; если его не передали, поле равно null.
    Поля из extra добавляются как есть. У исключения есть поле exc_info: весь текст ошибки одной строкой JSON."""

    def __init__(self, service: str, version: str):
        super().__init__()
        self.service, self.version = service, version

    def format(self, record: logging.LogRecord) -> str:
        moment = datetime.datetime.fromtimestamp(record.created, datetime.UTC)
        entry = {
            "time": moment.isoformat(timespec="milliseconds").replace("+00:00", "Z"),
            "level": record.levelname,
            "service": self.service,
            "version": self.version,
            "request_id": getattr(record, "request_id", None),
            "trace_id": getattr(record, "trace_id", None),
            "logger": record.name,
            "event": getattr(record, "event", None),
            "message": record.getMessage(),
        }
        for name, value in vars(record).items():
            if name not in STANDARD and name not in entry:
                entry[name] = value
        if record.exc_info:
            entry["exc_info"] = self.formatException(record.exc_info)
        # default=str: дата или путь в extra не должны уронить запись журнала
        return json.dumps(entry, ensure_ascii=False, default=str)


# ================================================================ З2. Идентификатор запроса в каждой записи

class RequestIdFilter(logging.Filter):
    """Добавляет в запись request_id и trace_id текущего запроса. Записи не отбрасывает: всегда возвращает True.

    trace_id (Т4.Б1.5, З3) – 32 шестнадцатеричных знака, как в заголовке traceparent и в адресе страницы Jaeger.
    Запись сделана вне запроса – поле равно null."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = current_request_id.get()
        context = trace.get_current_span().get_span_context()
        record.trace_id = trace.format_trace_id(context.trace_id) if context.is_valid else None
        return True


class SampleFilter(logging.Filter):
    """Повышенная сложность: из успешных запросов в журнал попадает доля rate, все остальные записи – всегда.

    Решение зависит только от request_id, поэтому оно одно во всех сервисах: путь запроса либо виден целиком,
    либо не виден совсем. Обычное random.random() оставило бы от пути случайные куски."""

    def __init__(self, rate: float):
        super().__init__()
        self.rate = rate

    def filter(self, record: logging.LogRecord) -> bool:
        if getattr(record, "event", None) != "http_request" or record.levelno > logging.INFO:
            return True
        return zlib.crc32((record.request_id or "").encode()) / 2**32 < self.rate


def setup_logging(service: str) -> None:
    """Один обработчик на весь процесс: стандартный вывод, JsonFormatter и RequestIdFilter."""
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter(service, settings.version))
    # фильтр стоит на обработчике: через него проходят записи всех регистраторов, и наших, и библиотек
    handler.addFilter(RequestIdFilter())
    if settings.log_sample < 1:
        handler.addFilter(SampleFilter(settings.log_sample))      # после RequestIdFilter: ему нужен request_id
    logging.basicConfig(level=settings.log_level.upper(), handlers=[handler], force=True)
    for name in ("uvicorn", "uvicorn.error"):           # у сервера uvicorn свои обработчики: убираем их,
        logging.getLogger(name).handlers.clear()        # и его записи идут через наш
        logging.getLogger(name).propagate = True
    logging.getLogger("uvicorn.access").disabled = True   # о запросах пишет write_access
    logging.getLogger("httpx").setLevel(logging.WARNING)


# ================================================================ З3. Журнал доступа

def safe_headers(headers) -> dict[str, str]:
    """Копия заголовков запроса, в которой значения секретных заголовков заменены на ***."""
    return {name: HIDDEN if name.lower() in SECRET_HEADERS else value for name, value in headers.items()}


def write_access(logger: logging.Logger, request, status: int, seconds: float) -> None:
    """Запись о запросе, событие http_request: метод, адрес без параметров, код, длительность в мс (число).

    Уровень: 5xx – ERROR, 4xx – WARNING, остальное – INFO, успешные проверки здоровья – DEBUG.
    У ошибок (код 400 и больше) есть заголовки запроса, секретные скрыты."""
    path = request.url.path
    if status >= 500:
        level = logging.ERROR
    elif status >= 400:
        level = logging.WARNING
    else:
        level = logging.DEBUG if path in QUIET_PATHS else logging.INFO
    fields = {"event": "http_request", "method": request.method, "path": path, "status": status,
              "duration_ms": round(seconds * 1000, 1)}
    if status >= 400:
        fields["headers"] = safe_headers(request.headers)
    logger.log(level, "%s %s %d", request.method, path, status, extra=fields)
