"""Готовая программа: завершить поездку и посмотреть, когда появятся отчет и уведомление (Т3.Б2.5).
Менять ее не нужно. Для демонстрации на защите (шаг 3).

    python tools/trip_demo.py                         шлюз http://127.0.0.1:8000, новая поездка
    python tools/trip_demo.py --distance 12.5
    python tools/trip_demo.py http://127.0.0.1:8000 --wait 120

Программа создает автомобиль (если его нет) и поездку, завершает ее через POST /api/trips/{id}/finish
и раз в полсекунды спрашивает GET /api/trips/{id}/report и GET /api/notifications?trip_id={id}.
Печатает, через сколько секунд после ответа на завершение появилось каждое. Если reports или notifications
остановлены, программа ждет: запустите их во втором окне (docker compose start reports) – событие
не потеряно, оно ждет в потоке. Только стандартная библиотека Python.
"""

import argparse
import json
import sys
import time
import urllib.error
import urllib.request

OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))      # без прокси компьютера
PLATE = "Д001ЕМ42"


def call(method: str, url: str, body: dict | None = None) -> tuple[int, object]:
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(url, data=data, method=method, headers={"Content-Type": "application/json"})
    try:
        with OPENER.open(request, timeout=10) as response:
            return response.status, json.loads(response.read() or b"null")
    except urllib.error.HTTPError as error:
        return error.code, None


def main() -> int:
    parser = argparse.ArgumentParser(description="Завершить поездку и дождаться отчета и уведомления")
    parser.add_argument("base", nargs="?", default="http://127.0.0.1:8000", help="адрес шлюза")
    parser.add_argument("--distance", type=float, default=7.5, help="расстояние поездки, км")
    parser.add_argument("--wait", type=float, default=60.0, help="сколько секунд ждать отчета и уведомления")
    args = parser.parse_args()
    api = args.base.rstrip("/") + "/api"

    status, cars = call("GET", f"{api}/cars")
    if status != 200:
        print(f"шлюз {api} не отвечает (код {status}): система запущена?")
        return 1
    car = next((c for c in cars if c["plate"] == PLATE), None)
    if car is None:
        _, car = call("POST", f"{api}/cars", {"plate": PLATE, "model": "Демонстрация"})
    _, trip = call("POST", f"{api}/trips", {"car_id": car["id"]})
    started = time.monotonic()
    status, _ = call("POST", f"{api}/trips/{trip['id']}/finish", {"distance_km": args.distance})
    answered = time.monotonic() - started
    print(f"поездка {trip['id']} завершена: ответ {status} за {answered:.2f} с".replace(".", ","))

    report = note = None
    deadline = time.monotonic() + args.wait
    while time.monotonic() < deadline and (report is None or note is None):
        if report is None and call("GET", f"{api}/trips/{trip['id']}/report")[0] == 200:
            report = time.monotonic() - started
            print(f"  отчет появился через {report:.2f} с".replace(".", ","))
        if note is None:
            code, notes = call("GET", f"{api}/notifications?trip_id={trip['id']}")
            if code == 200 and notes:
                note = time.monotonic() - started
                print(f"  уведомление через {note:.2f} с: {notes[0]['text']}".replace(".", ",", 1))
        time.sleep(0.5)
    if report is None or note is None:
        missing = ", ".join(name for name, value in (("отчета", report), ("уведомления", note)) if value is None)
        print(f"за {args.wait:.0f} с нет {missing}: сервис остановлен или событие не обработано "
              "(docker compose logs reports notifications)")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
