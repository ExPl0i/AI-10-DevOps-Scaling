"""Готовая программа: длинная поездка (Т4.Б1.5, повышенная сложность). Менять ее не нужно.

Запуск из папки server (стенд работает):
    python tools/long_trip.py                              500 снимков, стенд http://127.0.0.1:8080
    python tools/long_trip.py http://127.0.0.1:8090        другой стенд

Машина вернулась из дальнего рейса: 500 снимков уже в базе, еще три она присылает по одному. Программа печатает,
сколько ждал каждый, и сравнивает с обычной поездкой. Только стандартная библиотека Python.
"""

import argparse
import io
import sys
import time
import zipfile

from fleet import FRAMES, Fleet


def send(fleet: Fleet, trip: int, image: bytes) -> str:
    status, _ = fleet.call("POST", f"/trips/{trip}/frames", image)
    seconds, _, _, request_id = fleet.done[-1]
    return f"{seconds:6.2f} с, код {status}, X-Request-ID {request_id}".replace(".", ",")


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Длинная поездка")
    parser.add_argument("base", nargs="?", default="http://127.0.0.1:8080", help="адрес шлюза")
    parser.add_argument("--frames", type=int, default=500, help="сколько снимков уже в поездке")
    args = parser.parse_args()

    fleet = Fleet(args.base)
    car = fleet.cars(1)[0]
    *common, last = [path.read_bytes() for path in FRAMES]
    ordinary, long = (fleet.call("POST", "/trips", {"car_id": car, "note": note})[1]["id"]
                      for note in ("обычная поездка", "дальний рейс"))
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for number in range(args.frames):
            archive.writestr(f"{number:04d}.png", common[number % len(common)])
    # тело в виде bytes Fleet отправляет как снимок; сервису важен только сам архив
    status, batch = fleet.call("POST", f"/batches?trip_id={long}", buffer.getvalue())
    if status != 202:
        sys.exit(f"пакет не принят: код {status}")
    print(f"Поездка {long}: распознается пакет из {args.frames} снимков, меньше минуты…", flush=True)
    while fleet.call("GET", f"/batches/{batch['batch_id']}")[1]["status"] != "done":
        time.sleep(1)
    print(f"Обычная поездка {ordinary}, снимок: {send(fleet, ordinary, last)}")
    for _ in range(3):
        print(f"Поездка {long}, снимок:         {send(fleet, long, last)}")


if __name__ == "__main__":
    main()
