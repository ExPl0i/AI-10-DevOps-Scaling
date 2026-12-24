"""Готовый модуль: асинхронный клиент соседнего сервиса (Т3.Б2.2). Менять его не нужно.

AsyncServiceClient – близнец ServiceClient из clients.py, но на httpx.AsyncClient: каждый запрос –
сопрограмма, которую ждут через await. Правила те же, что у синхронного клиента:
    тайм-аут       подключение не дольше connect_timeout, ответ не дольше timeout секунд
    отказ          нет соединения или нет ответа вовремя – исключение ServiceUnavailable
    повторы        идемпотентные запросы (GET, PUT, DELETE) повторяются до attempts раз при отказе
                   соединения и ответах 502, 503, 504; пауза – await asyncio.sleep (aretry)
    предохранитель если передан breaker, после серии отказов сосед не вызывается вовсе
    X-Request-ID   идентификатор текущего запроса передается дальше
    копии          если передан replicas (common/replicas.py, Т4.Б2.3), каждая попытка идет в следующую
                   готовую копию соседа, и отказ записывается ее собственному предохранителю

    client = AsyncServiceClient("trips", "http://127.0.0.1:8001", timeout=5.0, attempts=3)
    response = await client.get("/trips/5")              # httpx.Response или исключение ServiceUnavailable
    trip, frames = await asyncio.gather(client.get("/trips/5"), vision.get("/trips/5/frames"))

Один клиент держит пул открытых соединений и обслуживает сколько угодно одновременных запросов.
Создается один раз на весь сервис, закрывается при остановке: await client.aclose().
"""

import asyncio
import logging

import httpx

from common.breaker import HALF_OPEN, CircuitBreaker
from common.clients import IDEMPOTENCY_HEADER, RETRY_METHODS, RETRY_STATUSES, ServiceUnavailable, TemporaryStatus
from common.replicas import Replicas
from common.request_id import REQUEST_ID_HEADER, current_request_id
from common.retry import aretry

logger = logging.getLogger("zhurnal.aclients")

# Сколько соединений клиент держит открытыми. По умолчанию у httpx 100 – для шлюза под нагрузкой мало.
LIMITS = httpx.Limits(max_connections=500, max_keepalive_connections=100)


class AsyncServiceClient:
    def __init__(self, name: str, base_url: str, timeout: float = 5.0, connect_timeout: float = 1.0,
                 attempts: int = 1, base_delay: float = 0.1, breaker: CircuitBreaker | None = None,
                 replicas: Replicas | None = None):
        self.name, self.base_url = name, base_url.rstrip("/")
        self.timeout, self.connect_timeout = timeout, connect_timeout
        self.attempts, self.base_delay, self.breaker = attempts, base_delay, breaker
        self.replicas = replicas
        # trust_env=False – не брать прокси из переменных HTTP_PROXY (соседи во внутренней сети)
        self.http = httpx.AsyncClient(base_url=self.base_url, trust_env=False, limits=LIMITS)

    def make_timeout(self, timeout: float | None = None) -> httpx.Timeout:
        read = timeout or self.timeout
        return httpx.Timeout(read, connect=min(self.connect_timeout, read))

    async def request(self, method: str, path: str, *, headers: dict | None = None, timeout: float | None = None,
                      safe: bool = False, **kwargs) -> httpx.Response:
        """Запрос к сервису. Возвращает ответ с любым кодом; если ответа нет – исключение ServiceUnavailable.
        safe=True – этот POST ничего не сохраняет, его можно повторить. kwargs передаются в httpx: json=, content=."""
        method = method.upper()
        headers = dict(headers or {})
        request_id = current_request_id.get()
        if request_id and REQUEST_ID_HEADER not in headers:
            headers[REQUEST_ID_HEADER] = request_id
        has_key = any(name.lower() == IDEMPOTENCY_HEADER.lower() for name in headers)
        attempts = self.attempts if safe or has_key or method in RETRY_METHODS else 1
        options = {"headers": headers, "timeout": self.make_timeout(timeout), **kwargs}
        tried = set()                          # копии, которые этот запрос уже пробовал

        async def once() -> httpx.Response:
            try:
                if self.replicas is None:
                    response = await self.http.request(method, path, **options)
                else:
                    response = await self.ask_replica(method, path, tried, **options)
            except httpx.TransportError as error:
                raise ServiceUnavailable(self.name, type(error).__name__) from error
            if response.status_code in RETRY_STATUSES:
                raise TemporaryStatus(response)
            return response

        if self.breaker is not None and not self.breaker.allow():
            raise ServiceUnavailable(self.name, f"предохранитель разомкнут, следующая попытка через "
                                                f"{self.breaker.retry_after:.1f} с")
        try:
            response = await aretry(once, attempts=attempts, base_delay=self.base_delay,
                                    retry_on=(ServiceUnavailable, TemporaryStatus))
        except TemporaryStatus as error:
            self._record(failed=True)
            return error.response
        except ServiceUnavailable as error:
            self._record(failed=True)
            logger.warning("%s %s%s: %s", method, self.base_url, path, error)
            raise
        except Exception:                      # как breaker.call синхронного клиента: любое исключение – отказ
            self._record(failed=True)
            raise
        except asyncio.CancelledError:
            # запрос отменили (тайм-аут вызывающего, клиент ушел) – это не отказ соседа; но если это была
            # пробная попытка полуоткрытого предохранителя, ее нужно завершить, иначе он ждал бы ее вечно
            if self.breaker is not None and self.breaker.state == HALF_OPEN:
                self.breaker.record_failure()
            raise
        self._record(failed=False)
        return response

    async def ask_replica(self, method: str, path: str, tried: set[str], **options) -> httpx.Response:
        """Одна попытка: запрос в следующую готовую копию. Не удалось соединиться – копия запроса не видела, поэтому
        следующая пробуется сразу, даже если это POST. Соединение было, а ответа нет – повторять ли, решает aretry."""
        while True:
            replica = self.replicas.pick(tried)
            if replica is None and tried:      # пробовали уже всех: начинаем круг заново
                tried.clear()
                raise ServiceUnavailable(self.name, "не ответила ни одна копия")
            if replica is None:
                raise ServiceUnavailable(self.name, "нет ни одной готовой копии")
            tried.add(replica.url)
            try:
                response = await self.http.request(method, replica.url + path, **options)
            except (httpx.ConnectError, httpx.ConnectTimeout):
                replica.breaker.record_failure()
            except httpx.TransportError:
                replica.breaker.record_failure()
                raise
            except asyncio.CancelledError:     # запрос отменил клиент: копия не виновата, но пробную попытку закрываем
                if replica.breaker.state == HALF_OPEN:
                    replica.breaker.record_failure()
                raise
            else:
                replica.breaker.record_success()
                return response

    def _record(self, failed: bool) -> None:
        if self.breaker is not None:
            (self.breaker.record_failure if failed else self.breaker.record_success)()

    async def get(self, path: str, **kwargs) -> httpx.Response:
        return await self.request("GET", path, **kwargs)

    async def post(self, path: str, **kwargs) -> httpx.Response:
        return await self.request("POST", path, **kwargs)

    async def delete(self, path: str, **kwargs) -> httpx.Response:
        return await self.request("DELETE", path, **kwargs)

    def check(self, response: httpx.Response) -> httpx.Response:
        """Ответ 5xx там, где ждали данные, для вызывающего – тоже отказ соседа."""
        if response.status_code >= 500:
            raise ServiceUnavailable(self.name, f"код ответа {response.status_code}")
        return response

    async def aclose(self) -> None:
        await self.http.aclose()
