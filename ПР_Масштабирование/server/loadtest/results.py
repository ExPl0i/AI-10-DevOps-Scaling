"""Разбор отчетов Locust (Т4.Б2.2, З2 и З4). Запуск из папки server:

    python -m loadtest.results ../reports/matrix          таблица процессов и потоков для ответы.md
    python -m loadtest.results ../reports/limit           таблица предельной нагрузки

Отчет – файл …_stats.csv: строка на каждый адрес и последняя строка Aggregated – все запросы вместе.
"""

import csv
import pathlib
import re
import sys

LIMIT_MS = 200                                             # цель: p95 меньше 200 мс


# ================================================================ З2. Отчет

def read_report(path) -> dict:
    """Строка Aggregated отчета Locust:
        rps      запросов в секунду             mean, p50, p95   время ответа, мс
        errors   сколько запросов с ошибкой"""
    with open(path, encoding="utf-8", newline="") as file:
        row = next(row for row in csv.DictReader(file) if row["Name"] == "Aggregated")
    return {"rps": float(row["Requests/s"]), "mean": float(row["Average Response Time"]), "p50": float(row["50%"]),
            "p95": float(row["95%"]), "errors": int(row["Failure Count"])}


# ================================================================ З4. Предел и закон Литтла

def in_system(rps: float, mean_ms: float) -> float:
    """Закон Литтла: сколько запросов в среднем находится в сервисе одновременно."""
    return rps * mean_ms / 1000


def best_rate(steps: list[dict], limit_ms: float = LIMIT_MS) -> int:
    """Наибольшая частота, которую сервис выдержал. Шаг – ответ read_report и поле asked: сколько запросов в секунду
    просили. Выдержал – значит p95 меньше предела, ошибок нет и сервис успевал: rps не меньше 95 % от asked.
    Не выдержан ни один шаг – 0. Удачный шаг после неудачного не считается: это везение."""
    best = 0
    for step in sorted(steps, key=lambda step: step["asked"]):
        if step["p95"] >= limit_ms or step["errors"] or step["rps"] < 0.95 * step["asked"]:
            break
        best = step["asked"]
    return best


# ================================================================ Повышенная сложность

def growth_per_hour(points: list[tuple[float, float]]) -> float:
    """Наклон прямой по методу наименьших квадратов: на сколько МБ в час растет память.
    points – пары (секунда испытания, память в МБ)."""
    n = len(points)
    middle_x, middle_y = sum(x for x, _ in points) / n, sum(y for _, y in points) / n
    slope = (sum((x - middle_x) * (y - middle_y) for x, y in points)
             / sum((x - middle_x) ** 2 for x, _ in points))
    return slope * 3600


# ================================================================ Готовая печать таблиц

def num(value: float, digits: int = 0) -> str:
    return f"{value:.{digits}f}".replace(".", ",")


def matrix_table(folder: pathlib.Path) -> str:
    lines = ["| Процессов | Потоков | Запросов в секунду | p50, мс | p95, мс |", "| --- | --- | --- | --- | --- |"]
    for path in sorted(folder.glob("p*_t*_stats.csv")):
        workers, threads = re.fullmatch(r"p(\d+)_t(\d+)_stats", path.stem).groups()
        found = read_report(path)
        lines.append(f"| {workers} | {threads} | {num(found['rps'])} | {num(found['p50'])} | {num(found['p95'])} |")
    return "\n".join(lines)


def read_steps(folder: pathlib.Path, name: str) -> list[dict]:
    """Шаги одного опыта: файлы <name>_<частота>_stats.csv."""
    return [{"asked": int(path.stem.split("_")[-2]), **read_report(path)}
            for path in sorted(folder.glob(f"{name}_[0-9]*_stats.csv"), key=lambda p: int(p.stem.split("_")[-2]))]


def limit_table(folder: pathlib.Path) -> str:
    lines = ["| Опыт | Предел, запросов в секунду | p95 на пределе, мс | Запросов в сервисе по закону Литтла |",
             "| --- | --- | --- | --- |"]
    for name in sorted({path.stem.rsplit("_", 2)[0] for path in folder.glob("*_[0-9]*_stats.csv")}):
        steps = read_steps(folder, name)
        best = best_rate(steps)
        step = next((step for step in steps if step["asked"] == best), None)
        lines.append(f"| {name} | {best} | {num(step['p95'])} | {num(in_system(step['rps'], step['mean']), 1)} |"
                     if step else f"| {name} | 0 | – | – |")
    return "\n".join(lines)


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    if len(sys.argv) != 2 or not pathlib.Path(sys.argv[1]).is_dir():
        sys.exit("Укажите папку с отчетами, например ../reports/matrix. Ее создает infra/measure_load.py")
    folder = pathlib.Path(sys.argv[1])
    print(matrix_table(folder) if list(folder.glob("p*_t*_stats.csv")) else limit_table(folder))


if __name__ == "__main__":
    main()
