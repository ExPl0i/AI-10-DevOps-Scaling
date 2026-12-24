"""Клиенты сервисов: как один сервис вызывает другой по сети (задания З2, З3, З6).

ServiceClient – общий клиент на httpx. Он отвечает за все, чего не было у вызова функции:
    тайм-аут       подключение не дольше connect_timeout, ответ не дольше timeout секунд (З2)
    отказ          нет соединения или нет ответа вовремя – исключение ServiceUnavailable (З2)
    повторы        идемпотентные запросы (GET, PUT, DELETE) повторяются до attempts раз, если сосед
                   не ответил или ответил 502, 503, 504 (З3)
    предохранитель если передан breaker, после серии отказов сосед не вызывается вовсе (З4)
    X-Request-ID   идентификатор текущего запроса передается дальше (З6)
    копии          если передан balance=True, запросы по очереди идут во все копии соседа (Т3.Б1.5, З5)

Поверх него – тонкие клиенты сервисов: TripsClient, VisionClient, ReportsClient. Их методы и есть
контракт соседа с точки зрения вызывающего: какой адрес, что приходит, что значит каждый код ответа.

    trips = TripsClient("http://127.0.0.1:8001", timeout=2.0, attempts=2)
    trip = trips.get_trip(5)        # словарь, None (поездки нет) или исключение ServiceUnavailable
"""

import itertools
import logging
import socket
import urllib.parse

import httpx

from common.breaker import CircuitBreaker, CircuitOpen
from common.request_id import REQUEST_ID_HEADER, current_request_id
from common.retry import retry

logger = logging.getLogger("zhurnal.clients")

RETRY_METHODS = {"GET", "PUT", "DELETE"}        # идемпотентные: повтор не меняет результат
RETRY_STATUSES = {502, 503, 504}                # временные отказы: повтор может помочь
IDEMPOTENCY_HEADER = "Idempotency-Key"


class ServiceUnavailable(Exception):
    """Соседний сервис не ответил: нет соединения, истек тайм-аут, разомкнут предохранитель
    или ответ 5xx на запрос, который должен был получиться."""

    def __init__(self, service: str, reason: str = ""):
        self.service, self.reason = service, reason
        super().__init__(f"сервис {service} недоступен" + (f" ({reason})" if reason else ""))

    @property
    def detail(self) -> str:
        """Текст для ответа 503: без технических подробностей, они остаются в журнале."""
        return f"сервис {self.service} недоступен"


class TemporaryStatus(Exception):
    """Сосед ответил 502, 503 или 504. Внутреннее исключение: по нему повтор понимает, что надо повторить."""

    def __init__(self, response: httpx.Response):
        self.response = response
        super().__init__(f"код ответа {response.status_code}")


class ServiceClient:
    def __init__(self, name: str, base_url: str, timeout: float = 5.0, connect_timeout: float = 1.0,
                 attempts: int = 1, base_delay: float = 0.1, breaker: CircuitBreaker | None = None,
                 balance: bool = False):
        self.name, self.base_url = name, base_url.rstrip("/")
        self.timeout, self.connect_timeout = timeout, connect_timeout
        self.attempts, self.base_delay, self.breaker = attempts, base_delay, breaker
        self.balance, self.turn = balance, itertools.count()
        # одно соединение на много запросов; trust_env=False – не брать прокси из переменных HTTP_PROXY:
        # соседи всегда во внутренней сети, а Docker передает настройки прокси компьютера в каждый контейнер
        self.http = httpx.Client(base_url=self.base_url, trust_env=False)

    def instance_url(self, path: str) -> str:
        """Полный адрес запроса в одну из копий соседа (balance=True, Т3.Б1.5, З5).

        Имя сервиса Compose (vision) указывает сразу на все его копии: DNS Docker возвращает их адреса списком.
        Обычное подключение по имени берет первый адрес, а система сортирует список одинаково, поэтому все
        запросы ушли бы в одну копию. Здесь адреса ищутся заново перед каждым запросом (копии могли добавиться
        или пропасть) и берутся по очереди – так делает балансировщик «по кругу» (round robin)."""
        parts = urllib.parse.urlsplit(self.base_url)
        try:
            found = socket.getaddrinfo(parts.hostname, parts.port or 80, type=socket.SOCK_STREAM)
        except socket.gaierror:
            return path                               # имя не найдено: пусть httpx сообщит об ошибке как обычно
        addresses = sorted({info[4][0] for info in found})
        address = addresses[next(self.turn) % len(addresses)]
        if ":" in address:                            # адрес IPv6 пишется в квадратных скобках
            address = f"[{address}]"
        return f"{parts.scheme}://{address}:{parts.port or 80}{parts.path}{path}"

    def make_timeout(self, timeout: float | None = None) -> httpx.Timeout:
        """Тайм-аут httpx: на ответ timeout секунд, на подключение – connect_timeout, но не больше timeout."""
        read = timeout or self.timeout
        return httpx.Timeout(read, connect=min(self.connect_timeout, read))

    def request(self, method: str, path: str, *, headers: dict | None = None, timeout: float | None = None,
                **kwargs) -> httpx.Response:
        """Запрос к сервису. Возвращает ответ с любым кодом, кроме случаев, когда ответа нет:
        тогда исключение ServiceUnavailable. Ответы 502, 503, 504 идемпотентных запросов повторяются;
        если и последняя попытка получила такой ответ, он возвращается (решать вызывающему).
        kwargs передаются в httpx: json=, content=, params=."""
        method = method.upper()
        headers = dict(headers or {})
        request_id = current_request_id.get()
        if request_id and REQUEST_ID_HEADER not in headers:
            headers[REQUEST_ID_HEADER] = request_id
        has_key = any(name.lower() == IDEMPOTENCY_HEADER.lower() for name in headers)
        attempts = self.attempts if method in RETRY_METHODS or has_key else 1

        def once() -> httpx.Response:
            try:
                url = self.instance_url(path) if self.balance else path
                response = self.http.request(method, url, headers=headers, timeout=self.make_timeout(timeout),
                                             **kwargs)
            except httpx.TransportError as error:            # ConnectError, ConnectTimeout, ReadTimeout, ...
                raise ServiceUnavailable(self.name, type(error).__name__) from error
            if response.status_code in RETRY_STATUSES:
                raise TemporaryStatus(response)
            return response

        def with_retries() -> httpx.Response:
            return retry(once, attempts=attempts, base_delay=self.base_delay,
                         retry_on=(ServiceUnavailable, TemporaryStatus))

        try:
            return self.breaker.call(with_retries) if self.breaker else with_retries()
        except TemporaryStatus as error:
            return error.response
        except CircuitOpen as error:
            raise ServiceUnavailable(self.name, str(error)) from None
        except ServiceUnavailable as error:
            logger.warning("%s %s%s: %s", method, self.base_url, path, error)
            raise

    def get(self, path: str, **kwargs) -> httpx.Response:
        return self.request("GET", path, **kwargs)

    def post(self, path: str, **kwargs) -> httpx.Response:
        return self.request("POST", path, **kwargs)

    def delete(self, path: str, **kwargs) -> httpx.Response:
        return self.request("DELETE", path, **kwargs)

    def check(self, response: httpx.Response) -> httpx.Response:
        """Ответ 5xx там, где ждали данные, для вызывающего – тоже отказ соседа."""
        if response.status_code >= 500:
            raise ServiceUnavailable(self.name, f"код ответа {response.status_code}")
        return response

    def close(self) -> None:
        self.http.close()


# ================================================================ Клиенты сервисов

class TripsClient(ServiceClient):
    """Клиент сервиса поездок. Им пользуются vision (принимать ли снимок) и reports (данные для отчета)."""

    def __init__(self, base_url: str, **options):
        super().__init__("trips", base_url, **options)

    def get_trip(self, trip_id: int) -> dict | None:
        """Поездка (модель TripOut сервиса поездок) или None, если такой поездки нет."""
        response = self.check(self.get(f"/trips/{trip_id}"))
        if response.status_code == 404:
            return None
        response.raise_for_status()
        return response.json()


class VisionClient(ServiceClient):
    """Клиент сервиса распознавания. Им пользуются trips (снимки поездки) и reports (знаки для отчета)."""

    def __init__(self, base_url: str, **options):
        super().__init__("vision", base_url, **options)

    def trip_stats(self, trip_id: int) -> dict:
        """frames_count, last_sign, signs, avg_confidence, uncertain_frames (как vision.trip_stats в Т3.Б1.1)."""
        response = self.check(self.get(f"/trips/{trip_id}/stats"))
        response.raise_for_status()
        return response.json()

    def delete_trip_frames(self, trip_id: int) -> int:
        """Удаляет снимки поездки, возвращает их число. DELETE идемпотентен: повтор ничего не испортит."""
        response = self.check(self.delete(f"/trips/{trip_id}/frames"))
        response.raise_for_status()
        return response.json()["deleted"]


class ReportsClient(ServiceClient):
    """Клиент сервиса отчетов. Им пользуется trips (отчет при завершении поездки, удаление)."""

    def __init__(self, base_url: str, **options):
        super().__init__("reports", base_url, **options)

    def build_report(self, trip_id: int) -> dict | None:
        """Строит отчет. Возвращает отчет или None, если сервис отчетов отказал по делу (404, 409)."""
        response = self.check(self.post(f"/reports/{trip_id}"))
        if response.status_code in (404, 409):
            logger.warning("отчет по поездке %s не построен: %s", trip_id, response.json().get("detail"))
            return None
        response.raise_for_status()
        return response.json()

    def delete_report(self, trip_id: int) -> int:
        response = self.check(self.delete(f"/reports/{trip_id}"))
        response.raise_for_status()
        return response.json()["deleted"]
