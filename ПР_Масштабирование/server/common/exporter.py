"""Экспортер: длина очереди Celery и неподтвержденные события потока (Т4.Б1.4, З3).

Сервис exporter стенда – это программа: python -m common.exporter. Redis не умеет отвечать Prometheus,
поэтому между ними стоит переводчик. На каждый приход Prometheus вызывается collect(): экспортер спрашивает Redis
и тут же отвечает. Своих чисел он не хранит.
"""

import logging
import signal
import threading

import redis
from prometheus_client import CollectorRegistry, start_http_server
from prometheus_client.core import GaugeMetricFamily
from prometheus_client.registry import Collector

from common.events import TRIPS_STREAM, redis_client
from common.logs import setup_logging
from config import settings

logger = logging.getLogger("zhurnal.exporter")

QUEUE = "celery"               # список Redis: задачи, которые еще никто не взял
UNACKED = "unacked"            # хеш Redis: задачи, которые воркер взял, но не закончил
PORT = 8000


# ================================================================ З3. Числа из Redis

class QueueCollector(Collector):
    """Метрики: celery_queue_length, celery_unacked, stream_pending{group}, stream_lag{group}, redis_up."""

    def __init__(self, r: redis.Redis):
        self.r = r

    def collect(self):
        """Redis не отвечает – одна метрика redis_up 0. Прошлые значения повторять нельзя: они уже неправда."""
        try:
            waiting, taken = self.r.llen(QUEUE), self.r.hlen(UNACKED)
        except redis.RedisError as error:
            logger.warning("Redis недоступен: %s", error, extra={"event": "redis_unavailable"})
            yield GaugeMetricFamily("redis_up", "Отвечает ли Redis", value=0)
            return
        yield GaugeMetricFamily("redis_up", "Отвечает ли Redis", value=1)
        yield GaugeMetricFamily("celery_queue_length", "Задачи в очереди", value=waiting)
        yield GaugeMetricFamily("celery_unacked", "Задачи, которые выполняются сейчас", value=taken)

        pending = GaugeMetricFamily("stream_pending", "События выданы, но не подтверждены", labels=["group"])
        lag = GaugeMetricFamily("stream_lag", "События, которые группа еще не читала", labels=["group"])
        for group in self.groups():
            pending.add_metric([group["name"]], group["pending"])
            lag.add_metric([group["name"]], group["lag"] or 0)
        yield pending
        yield lag

    def groups(self) -> list[dict]:
        """Группы потребителей потока (XINFO GROUPS). Потока еще нет – пустой список."""
        try:
            return self.r.xinfo_groups(TRIPS_STREAM)
        except redis.RedisError:
            return []


# ================================================================ Готовое: запуск

def main() -> None:
    setup_logging("exporter")
    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())       # docker stop
    registry = CollectorRegistry()
    registry.register(QueueCollector(redis_client(settings.redis_url)))
    start_http_server(PORT, registry=registry)
    logger.info("экспортер запускается", extra={"event": "service_started"})
    stop.wait()


if __name__ == "__main__":
    main()
