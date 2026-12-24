"""Готовый сценарий: машины с новыми камерами (Т4.Б2.3). Кадр 2400 × 1800 точек, POST /api/classify через шлюз.

Запуск из папки ПР_…, стенд уже работает:
    locust -f server/loadtest/frame_user.py --headless -u 40 -r 40 -t 90s -H http://localhost:8090 \
           --csv reports/z4 --only-summary
Каждая машина шлет один кадр в секунду, что бы сервис ни отвечал: 40 машин – 40 кадров в секунду.
Прежние снимки, 32 × 32 точки, распознаются почти даром. Большой кадр надо раскодировать и уменьшить, и работы у
копии распознавания становится в несколько раз больше, чем у шлюза.
"""

import io
import os
import random
import time

import gevent
from car_user import PHOTOS
from locust import FastHttpUser, task
from PIL import Image

SIZE = tuple(int(side) for side in os.environ.get("FRAME", "2400x1800").split("x"))
JPEG = {"Content-Type": "image/jpeg"}


def camera_frame(photo: bytes) -> bytes:
    """Снимок знака, увеличенный до размера кадра камеры, файл JPEG."""
    buffer = io.BytesIO()
    Image.open(io.BytesIO(photo)).convert("RGB").resize(SIZE).save(buffer, "JPEG", quality=85)
    return buffer.getvalue()


FRAMES = [camera_frame(photo) for photo in PHOTOS[:40]]


class FrameUser(FastHttpUser):
    def on_start(self):
        self.second = time.perf_counter()                  # начало «своей» секунды
        gevent.sleep(self.next_pause())

    def next_pause(self) -> float:
        """Сколько ждать до случайного момента внутри своей секунды: иначе все машины слали бы кадры залпом."""
        return max(0.0, self.second + random.random() - time.perf_counter())

    def wait_time(self) -> float:
        self.second += 1
        return self.next_pause()

    @task
    def classify(self):
        self.client.post("/api/classify", data=random.choice(FRAMES), headers=JPEG)
