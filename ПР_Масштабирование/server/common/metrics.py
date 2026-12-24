"""Метрики сервиса для Prometheus (Т4.Б1.4, З1).

    record_request(request, 200, 0.024)      учесть один запрос (вызывает common/request_id.py)
    GET /metrics                             все метрики процесса текстом (адрес подключает common/service.py)

Prometheus сам приходит за метриками каждые 5 секунд. Имя сервиса и стенда он добавляет к каждой метрике
метками service и project, поэтому здесь этих меток нет.
"""

from prometheus_client import Counter, Gauge, Histogram

# Границы корзин гистограммы, с. Частый вопрос к графику – «уложились ли в 0,25 с», поэтому такая граница есть
BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10)
QUIET_PATHS = {"/health", "/ready", "/metrics"}      # служебные запросы: их шлют Docker и Prometheus, а не пользователи
UNKNOWN = "unknown"                                  # маршрут запроса на адрес, которого нет

APP_INFO = Gauge("app_info", "Всегда 1; номер выпуска – в метке version", ["version"])

# ================================================================ З1. Частота, ошибки, длительность

HTTP_REQUESTS = Counter("http_requests_total", "Сколько запросов обработано",
                        ["method", "route", "status"])
HTTP_SECONDS = Histogram("http_request_duration_seconds", "Длительность запроса, с",
                         ["method", "route"], buckets=BUCKETS)


def route_template(request) -> str:
    """Шаблон адреса, а не сам адрес: /trips/{trip_id} вместо /trips/12.

    Шлюз называет шаблон сам и кладет его в request.scope["metric_route"]. У остальных сервисов шаблон есть
    у маршрута FastAPI: request.scope["route"].path. Маршрут не найден – UNKNOWN."""
    ready = request.scope.get("metric_route")
    if ready:
        return ready
    route = request.scope.get("route")
    return route.path if route else UNKNOWN


def record_request(request, status: int, seconds: float) -> None:
    """Учитывает один запрос: счетчик и гистограмма. Служебные адреса QUIET_PATHS не считаются."""
    if request.url.path in QUIET_PATHS:
        return
    route = route_template(request)
    HTTP_REQUESTS.labels(method=request.method, route=route, status=str(status)).inc()
    HTTP_SECONDS.labels(method=request.method, route=route).observe(seconds)
