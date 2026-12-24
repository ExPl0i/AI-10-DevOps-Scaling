"""Нагрузочный генератор (задание З1): total запросов к адресу, не больше concurrency одновременно.

Запуск из папки server (система уже работает):
    python tools/load.py http://127.0.0.1:8000/api/trips/1 --total 500 --concurrency 50

Печатает, сколько запросов выполнено и сколько с ошибкой, число запросов в секунду и время ответа:
медиану, 95-й процентиль и наибольшее. Медиана – «обычный» запрос: половина ответила быстрее.
95-й процентиль – «невезучий»: 95 % ответили быстрее, 5 % – медленнее. Среднее время не печатается:
один запрос на 30 секунд испортит среднее сотни быстрых, а пользователи медленный запрос запомнят.
"""

import argparse
import asyncio
import math
import sys
import time
from dataclasses import dataclass

import httpx


@dataclass
class Result:
    """Один запрос: код ответа (None – ответа нет: нет соединения или истек тайм-аут) и время, с."""
    status: int | None
    seconds: float


def percentile(values: list[float], q: float) -> float:
    """q-й процентиль (q от 0 до 100) с линейной интерполяцией между соседними значениями.

    Значения сортируются; процентиль q лежит в позиции (n − 1) × q / 100 (счет с нуля). Если позиция
    дробная, берется точка на отрезке между двумя соседями: для [1, 2, 3, 4] медиана (q = 50) в позиции 1,5 –
    посередине между 2 и 3, то есть 2,5. Так же считают numpy.percentile и Excel (ПРОЦЕНТИЛЬ.ВКЛ)."""
    if not values:
        raise ValueError("нет значений: процентиль пустого списка не определен")
    if not 0 <= q <= 100:
        raise ValueError("q должно быть от 0 до 100")
    ordered = sorted(values)
    position = (len(ordered) - 1) * q / 100
    low, high = math.floor(position), math.ceil(position)
    return ordered[low] + (ordered[high] - ordered[low]) * (position - low)


def summarize(results: list[Result], elapsed: float) -> dict:
    """Сводка нагрузочного теста. elapsed – сколько секунд шел весь тест.

    total     сколько запросов выполнено
    errors    сколько без ответа или с кодом 500 и больше (ошибка сервера)
    rps       запросов в секунду: total / elapsed, с одним знаком после запятой
    median_ms, p95_ms, max_ms – время ответа в миллисекундах по всем запросам, с одним знаком после запятой
    """
    if not results:
        raise ValueError("нет результатов")
    times = [r.seconds * 1000 for r in results]
    return {
        "total": len(results),
        "errors": sum(1 for r in results if r.status is None or r.status >= 500),
        "rps": round(len(results) / elapsed, 1),
        "median_ms": round(percentile(times, 50), 1),
        "p95_ms": round(percentile(times, 95), 1),
        "max_ms": round(max(times), 1),
    }


async def run_load(url: str, total: int, concurrency: int, timeout: float = 30.0) -> tuple[list[Result], float]:
    """Выполняет total запросов GET к url, не больше concurrency одновременно.
    Возвращает список результатов и сколько секунд шел весь тест.

    Один клиент httpx.AsyncClient на весь тест: он держит соединения открытыми и переиспользует их,
    как браузеры и другие сервисы. Семафор пропускает к серверу не больше concurrency запросов сразу:
    так ведут себя concurrency пользователей, каждый из которых шлет следующий запрос после ответа."""
    semaphore = asyncio.Semaphore(concurrency)
    limits = httpx.Limits(max_connections=concurrency, max_keepalive_connections=concurrency)
    async with httpx.AsyncClient(timeout=timeout, limits=limits, trust_env=False) as client:

        async def one() -> Result:
            async with semaphore:
                started = time.perf_counter()
                try:
                    response = await client.get(url)
                    status = response.status_code
                except httpx.HTTPError:
                    status = None
                return Result(status, time.perf_counter() - started)

        started = time.perf_counter()
        results = await asyncio.gather(*(one() for _ in range(total)))
        return list(results), time.perf_counter() - started


def report(summary: dict) -> str:
    """Сводка одной строкой таблицы для ответы.md: числа с десятичной запятой."""
    def num(value):
        return f"{value}".replace(".", ",")
    return (f"запросов {summary['total']}, ошибок {summary['errors']}, в секунду {num(summary['rps'])}; "
            f"время ответа, мс: медиана {num(summary['median_ms'])}, 95 % {num(summary['p95_ms'])}, "
            f"наибольшее {num(summary['max_ms'])}")


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")         # русский текст и при выводе в файл на Windows
    parser = argparse.ArgumentParser(description="Нагрузочный тест: total запросов GET, concurrency одновременно")
    parser.add_argument("url", help="адрес, например http://127.0.0.1:8000/api/trips/1")
    parser.add_argument("--total", type=int, default=200, help="сколько запросов всего (200)")
    parser.add_argument("--concurrency", type=int, default=20, help="сколько одновременно (20)")
    args = parser.parse_args()
    results, elapsed = asyncio.run(run_load(args.url, args.total, args.concurrency))
    print(f"{args.url}: {args.concurrency} одновременно, {elapsed:.1f} с".replace(".", ","))
    print(report(summarize(results, elapsed)))


if __name__ == "__main__":
    main()
