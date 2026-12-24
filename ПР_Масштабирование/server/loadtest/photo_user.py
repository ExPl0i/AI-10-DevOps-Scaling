"""Готовый сценарий: только распознавание, POST /classify прямо в сервис vision (Т4.Б2.2, З2 и З4).
Его запускает infra/measure_load.py. Два вида нагрузки, выбор – переменной OPEN:

    OPEN=0   закрытая модель: каждый пользователь ждет ответа и сразу шлет следующий снимок.
             Одновременных запросов всегда столько же, сколько пользователей (-u)
    OPEN=1   открытая модель: каждый пользователь шлет один снимок в секунду, что бы сервис ни отвечал.
             Запросов в секунду столько же, сколько пользователей. Момент внутри секунды случайный.
             Готовая пауза Locust constant_throughput(1) здесь не подходит: с ней все пользователи шлют снимки
             одновременно, залпом раз в секунду, и сервис выглядит хуже, чем он есть
"""

import itertools
import os
import random
import time

import gevent
from car_user import PHOTOS, PNG
from locust import FastHttpUser, task

OPEN = os.environ.get("OPEN") == "1"


class PhotoUser(FastHttpUser):
    numbers = itertools.count()

    def on_start(self):
        self.second = time.perf_counter()                  # начало «своей» секунды
        gevent.sleep(self.next_pause())

    def next_pause(self) -> float:
        """Сколько ждать до случайного момента внутри своей секунды."""
        return max(0.0, self.second + random.random() - time.perf_counter()) if OPEN else 0.0

    def wait_time(self) -> float:
        self.second += 1
        return self.next_pause()

    @task
    def classify(self):
        self.client.post("/classify", data=PHOTOS[next(self.numbers) % len(PHOTOS)], headers=PNG)
