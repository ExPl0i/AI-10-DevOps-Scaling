"""Нагрузка «автопарк» (Т4.Б2.2, З1): машины присылают снимки и изредка открывают страницу своей поездки.

Запуск из папки ПР_…, стенд уже работает:
    locust -f server/loadtest/car_user.py --headless -u 30 -r 10 -t 30s -H http://localhost:8090 \
           --csv reports/z1 --only-summary
    -u 30     сколько машин одновременно       -t 30s   сколько длится испытание
    -r 10     сколько машин добавлять в секунду --csv    куда записать отчет (z1_stats.csv и другие)
Без --headless откроется страница http://localhost:8089 с графиками.
"""

import pathlib
import random
import zipfile

from locust import FastHttpUser, between, task

ARCHIVE = pathlib.Path(__file__).resolve().parents[1] / "data" / "batch_500.zip"
with zipfile.ZipFile(ARCHIVE) as archive:
    PHOTOS = [archive.read(name) for name in sorted(archive.namelist()) if name.endswith(".png")]
LETTERS = "АВЕКМНОРСТУХ"
PNG = {"Content-Type": "image/png"}


def new_plate() -> str:
    """Случайный номер, например К482РТ142: у каждого запуска свои машины."""
    letters = random.choices(LETTERS, k=3)
    return f"{letters[0]}{random.randint(1, 999):03d}{letters[1]}{letters[2]}142"


# ================================================================ З1. Сценарий

class CarUser(FastHttpUser):
    """Одна машина. Locust создает столько таких объектов, сколько задано ключом -u."""

    wait_time = between(1, 3)                              # пауза между действиями, с: машина едет

    def on_start(self):
        """Выполняется один раз, когда машина появляется: новая машина и ее поездка."""
        car = self.client.post("/api/cars", json={"plate": new_plate(), "model": "нагрузка"}).json()
        self.trip = self.client.post("/api/trips", json={"car_id": car["id"]}).json()["id"]

    @task(9)
    def photo(self):
        """Снимок с камеры. name – одна строка отчета на все поездки, иначе их было бы столько же, сколько машин."""
        self.client.post(f"/api/trips/{self.trip}/frames", data=random.choice(PHOTOS), headers=PNG,
                         name="/api/trips/[id]/frames")

    @task(1)
    def page(self):
        self.client.get(f"/api/trips/{self.trip}/page", name="/api/trips/[id]/page")

    def on_stop(self):
        self.client.post(f"/api/trips/{self.trip}/finish", json={"distance_km": 5}, name="/api/trips/[id]/finish")
