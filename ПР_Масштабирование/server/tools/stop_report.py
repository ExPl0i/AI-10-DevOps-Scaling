"""Отчеты со знаком «Стоп»: сколько раз каждый автомобиль проехал мимо него.

    python tools/stop_report.py                          шлюз http://127.0.0.1:8000
    python tools/stop_report.py http://127.0.0.1:8000 --min 2
Нужна запущенная система. Только стандартная библиотека Python.
"""

import argparse
import json
import sys
import urllib.error
import urllib.request

OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))      # без прокси компьютера


def load_reports(base: str) -> list[dict]:
    """Все отчеты через шлюз. Шлюз не ответил – программа заканчивается с понятным сообщением."""
    url = f"{base.rstrip('/')}/api/reports"
    try:
        with OPENER.open(url, timeout=10) as response:
            return json.loads(response.read())
    except urllib.error.URLError as error:
        sys.exit(f"шлюз не ответил по адресу {url}: {error.reason}")


def count_by_car(reports: list[dict], minimum: int = 0, totals: dict | None = None) -> dict[str, int]:
    """Сумма знаков «Стоп» по номерам автомобилей. totals – итоги, к которым нужно прибавить (по умолчанию пустые)."""
    totals = {} if totals is None else totals
    for report in reports:
        if report["stop_signs"] is None or report["stop_signs"] < minimum:
            continue
        totals[report["car_plate"]] = totals.get(report["car_plate"], 0) + report["stop_signs"]
    return totals


def main() -> None:
    parser = argparse.ArgumentParser(description="Знаки «Стоп» по автомобилям")
    parser.add_argument("base", nargs="?", default="http://127.0.0.1:8000", help="адрес шлюза")
    parser.add_argument("--min", type=int, default=0, help="учитывать отчеты, где знаков не меньше")
    args = parser.parse_args()
    for plate, count in sorted(count_by_car(load_reports(args.base), args.min).items()):
        print(f"{plate:<10} {count}")


if __name__ == "__main__":
    main()
