"""Готовая программа: автопарк. Машины открывают поездки, присылают снимки и завершают поездки (Т4.Б1.3).
Менять ее не нужно. По этому потоку строятся журналы, графики и трассы всей темы.

Запуск из папки server (стенд работает):
    python tools/fleet.py                              30 машин, стенд http://127.0.0.1:8080
    python tools/fleet.py --cars 10 --frames 3         10 машин, по 3 снимка в поездке
    python tools/fleet.py --forever                    машины ездят, пока не нажать Ctrl+C
    python tools/fleet.py --delete 5                   удалить 5 последних завершенных поездок

За поездку машина делает: POST /api/trips, снимки POST /api/trips/{id}/frames, POST /api/trips/{id}/finish,
GET /api/trips/{id}. Каждая десятая машина ошибается номером поездки и получает ответ 404. Каждый запрос несет
свой X-Request-ID, поэтому программа может назвать идентификаторы самого долгого запроса и всех отказов 5xx.
Только стандартная библиотека Python.
"""

import argparse
import concurrent.futures
import json
import pathlib
import sys
import time
import urllib.error
import urllib.request
import uuid
from collections import Counter

OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))      # без прокси компьютера
FRAMES = sorted((pathlib.Path(__file__).resolve().parents[1] / "data" / "batch_20").glob("*.png"))
WRONG_TRIP = 99_999_999


class Fleet:
    def __init__(self, base: str):
        self.api = base.rstrip("/") + "/api"
        self.done: list[tuple[float, int, str, str]] = []       # длительность, код, запрос, X-Request-ID

    def call(self, method: str, path: str, body: dict | bytes | None = None):
        """Один запрос. Возвращает (код, ответ); нет соединения – код 0."""
        request_id = uuid.uuid4().hex
        headers = {"X-Request-ID": request_id, "Authorization": "Bearer fleet-secret-token"}
        if isinstance(body, dict):
            body, headers["Content-Type"] = json.dumps(body).encode(), "application/json"
        elif body is not None:
            headers["Content-Type"] = "image/png"
        request = urllib.request.Request(self.api + path, data=body, method=method, headers=headers)
        started = time.perf_counter()
        try:
            with OPENER.open(request, timeout=30) as answer:
                status, found = answer.status, json.loads(answer.read() or b"null")
        except urllib.error.HTTPError as error:
            status, found = error.code, None
        except OSError:
            status, found = 0, None
        self.done.append((time.perf_counter() - started, status, f"{method} {path}", request_id))
        return status, found

    def drive(self, number: int, car_id: int, frames: int) -> None:
        """Одна поездка одной машины."""
        status, trip = self.call("POST", "/trips", {"car_id": car_id, "note": f"автопарк, машина {number}"})
        if status != 201:
            return
        for index in range(frames):
            image = FRAMES[(number + index) % len(FRAMES)].read_bytes()
            self.call("POST", f"/trips/{trip['id']}/frames", image)
        self.call("POST", f"/trips/{trip['id']}/finish", {"distance_km": 5.0 + number})
        self.call("GET", f"/trips/{WRONG_TRIP if number % 10 == 0 else trip['id']}")

    def cars(self, count: int) -> list[int]:
        """Номера записей машин М001КЕ142, М002КЕ142 и дальше; которых нет – создаются."""
        _, found = self.call("GET", "/cars")
        known = {car["plate"]: car["id"] for car in found or []}
        for number in range(1, count + 1):
            plate = f"М{number:03d}КЕ142"
            if plate not in known:
                status, car = self.call("POST", "/cars", {"plate": plate, "model": "беспилотник"})
                if status != 201:
                    sys.exit(f"машина {plate} не создана: код {status}. Стенд {self.api} работает?")
                known[plate] = car["id"]
        return [known[f"М{number:03d}КЕ142"] for number in range(1, count + 1)]

    def round(self, cars: list[int], frames: int) -> None:
        with concurrent.futures.ThreadPoolExecutor(max_workers=5) as pool:
            list(pool.map(lambda item: self.drive(*item, frames), enumerate(cars, start=1)))

    def delete(self, count: int) -> None:
        _, trips = self.call("GET", "/trips?status=finished")
        for trip in sorted(trips or [], key=lambda one: -one["id"])[:count]:
            self.call("DELETE", f"/trips/{trip['id']}")

    def report(self, seconds: float) -> None:
        codes = Counter(status for _, status, _, _ in self.done)
        text = ", ".join(f"{code}: {count}" for code, count in sorted(codes.items()))
        print(f"запросов {len(self.done)} за {seconds:.1f} с; коды ответа – {text}".replace(".", ","))
        slowest = max(self.done)
        print(f"самый долгий: {slowest[2]}, {slowest[0] * 1000:.0f} мс, X-Request-ID {slowest[3]}")
        for _, status, request, request_id in self.done:
            if status == 0 or status >= 500:
                print(f"отказ {status}: {request}, X-Request-ID {request_id}")


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Автопарк: поток запросов к стенду")
    parser.add_argument("base", nargs="?", default="http://127.0.0.1:8080", help="адрес шлюза")
    parser.add_argument("--cars", type=int, default=30, help="сколько машин")
    parser.add_argument("--frames", type=int, default=2, help="снимков в поездке")
    parser.add_argument("--forever", action="store_true", help="повторять, пока не нажать Ctrl+C")
    parser.add_argument("--delete", type=int, default=0, metavar="N", help="только удалить N последних поездок")
    args = parser.parse_args()

    fleet, started = Fleet(args.base), time.perf_counter()
    try:
        if args.delete:
            fleet.delete(args.delete)
        else:
            cars = fleet.cars(args.cars)
            fleet.round(cars, args.frames)
            while args.forever:
                fleet.round(cars, args.frames)
    except KeyboardInterrupt:
        pass
    fleet.report(time.perf_counter() - started)


if __name__ == "__main__":
    main()
