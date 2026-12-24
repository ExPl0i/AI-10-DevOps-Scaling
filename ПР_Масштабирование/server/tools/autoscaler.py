"""Автомасштабировщик: измерить, решить, применить – и так каждые 5 секунд (Т4.Б2.3, З4).

    python tools/autoscaler.py                           сервис vision стенда zhurnal_proverka, остановить – Ctrl+C
    python tools/autoscaler.py --service worker          повышенная сложность: воркеры по длине очереди
    python tools/autoscaler.py --project zhurnal_prod    стенд эксплуатации

Числа дает Prometheus, поэтому наблюдение должно быть включено: python infra/setup.py --observe.
Каждая строка вывода – готовая строка таблицы для ответы.md.
"""

import argparse
import json
import sys
import time
import urllib.parse
import urllib.request

from scaling import Stabilizer, decide  # noqa: F401  decide понадобится в З4
from stand import Copy, Stand, StandError

PROMETHEUS = "http://localhost:9090"
EVERY, WINDOW = 5.0, 60.0                                # период, с; окно стабилизации, с (у Kubernetes 15 и 300)
RULES = {"vision": {"target": 0.6, "minimum": 3, "maximum": 6},      # цель – загрузка процессора 60 %
         "worker": {"target": 20, "minimum": 1, "maximum": 4}}       # цель – 20 задач в очереди на одного воркера


def ask_prometheus(query: str) -> float | None:
    """Ответ Prometheus одним числом. Данных нет или Prometheus не отвечает – None."""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(f"{PROMETHEUS}/api/v1/query?{urllib.parse.urlencode({'query': query})}", timeout=5) as answer:
            found = json.loads(answer.read())["data"]["result"]
    except OSError:
        return None
    return float(found[0]["value"][1]) if found else None


# ================================================================ З4. Измерить и применить

def measure(stand: Stand, service: str, copies: list[Copy], ask=ask_prometheus) -> float | None:
    """Метрика на одну копию: у vision – загрузка процессора (1 – копия занята полностью), у worker – задач в очереди.

    У Prometheus берется сумма по всем копиям и делится на их число сейчас. Среднее, посчитанное самим Prometheus,
    не подошло бы: у копии, которая только что запустилась, чисел за 20 секунд еще нет."""
    # TODO З4: сумма rate(process_cpu_seconds_total…[20s]) по копиям, деленная на сумму их пределов copy.cpus
    # Повышенная сложность: service == "worker" – длина очереди, деленная на число воркеров
    raise NotImplementedError("З4: измерения еще нет")


def step(stand: Stand, service: str, memory: Stabilizer, now: float,
         ask=ask_prometheus) -> tuple[int, float | None, int]:
    """Один проход: измерить, решить, применить. Возвращает (было копий, метрика, стало копий)."""
    # TODO З4: у копий разные версии – идет обновление, ничего не менять
    # TODO З4: измерить, decide по правилу RULES[service], memory.choose, scale, если число изменилось
    raise NotImplementedError("З4: прохода еще нет")


# ================================================================ Готовый цикл

def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Автомасштабировщик")
    parser.add_argument("--project", default="zhurnal_proverka", help="имя стенда")
    parser.add_argument("--service", default="vision", choices=sorted(RULES))
    args = parser.parse_args()
    stand, memory = Stand(args.project), Stabilizer(WINDOW)
    print("| Время | Копий было | Метрика | Копий стало |\n| --- | --- | --- | --- |", flush=True)
    while True:
        began = time.monotonic()
        try:
            before, metric, after = step(stand, args.service, memory, began)
        except StandError as error:
            print(f"решение не применено: {error}", flush=True)
        else:
            text = "нет данных" if metric is None else f"{metric:.0%}" if args.service == "vision" else f"{metric:.0f}"
            print(f"| {time.strftime('%H:%M:%S')} | {before} | {text.replace('%', ' %')} | {after} |", flush=True)
        time.sleep(max(0.0, began + EVERY - time.monotonic()))


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
