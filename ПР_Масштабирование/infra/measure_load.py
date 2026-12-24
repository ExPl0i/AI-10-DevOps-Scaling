"""Готовая программа: нагрузочные испытания сервиса vision (Т4.Б2.2). Отчеты Locust складываются в папку reports.

    python infra/measure_load.py build                  собрать образы vision и model из папки server
    python infra/measure_load.py matrix                 З2: 1, 2, 4 процесса и 1, 2, 4 потока, две-три минуты
    python infra/measure_load.py limit --batch 1        З4: предельная нагрузка без пакетов, около минуты
    python infra/measure_load.py limit --batch 32       то же с пакетами, полторы минуты
    python infra/measure_load.py soak --minutes 20      повышенная сложность: растет ли память

Ключи limit: --call 10 – цена вызова модели, мс («видеокарта»; 0 – наша модель как есть), --adaptive.

Запускается один контейнер vision, у него 2 процессора из всех, что есть на компьютере: остальные нужны Locust,
иначе он измерил бы сам себя. База и соседи не нужны. После замера контейнер и его том удаляются.
"""

import argparse
import csv
import os
import pathlib
import re
import subprocess
import sys
import time

import local_stand
import measure_vision as one

NAME, CPUS, WAIT_MS = "zhurnal_zamer", "2", 5
ROOT = pathlib.Path(__file__).resolve().parents[1]
REPORTS, SCENARIO = ROOT / "reports", ROOT / "server" / "loadtest" / "photo_user.py"
USERS, SECONDS = 32, 8                                     # З2: одновременных запросов; длительность одного замера
STEPS = {1: (20, 40, 60, 80, 100, 120), 32: (50, 100, 150, 200, 250, 300, 350, 400, 450)}      # З4: запросов в секунду


def start(workers: int = 1, threads: int = 2, batch: int = 1, call_ms: float = 0, adaptive: bool = False) -> str:
    """Запускает контейнер vision с заданными настройками. Возвращает его адрес."""
    one.remove()
    settings = {"MODEL_THREADS": threads, "BATCH_SIZE": batch, "BATCH_WAIT_MS": WAIT_MS,
                "MODEL_CALL_DELAY_MS": call_ms, "BATCH_ADAPTIVE": adaptive}
    one.docker("run", "--rm", "--network", "none", "-v", f"{NAME}:/models", one.MODEL)
    one.docker("run", "-d", "--name", NAME, "--cpus", CPUS, *(f"-e{key}={value}" for key, value in settings.items()),
               "-v", f"{NAME}:/models:ro", "-p", "127.0.0.1::8000", one.VISION,
               "uvicorn", "vision.app:app", "--host", "0.0.0.0", "--port", "8000", "--reset-contextvars",
               "--workers", str(workers))
    address = "http://" + one.docker("port", NAME, "8000").splitlines()[0]
    began, ready = time.monotonic(), 0
    while time.monotonic() - began < 60:
        try:
            one.ask(address + "/ready")
            ready += 1                                     # процессов несколько, и отвечает случайный
            if ready >= 5 * workers:
                return address
        except OSError:
            ready = 0
            time.sleep(0.1)
    raise local_stand.StandError("за 60 с сервис не готов:\n" + one.docker("logs", "--tail", "15", NAME))


def locust(address: str, report: pathlib.Path, users: int, seconds: float, opened: bool = False) -> None:
    """Одно испытание. opened – открытая модель нагрузки: каждый пользователь шлет снимок в секунду."""
    report.parent.mkdir(parents=True, exist_ok=True)
    done = subprocess.run(
        [sys.executable, "-m", "locust", "-f", str(SCENARIO), "--headless", "-u", str(users), "-r", str(users),
         "-t", f"{seconds:.0f}s", "-H", address, "--csv", str(report), "--only-summary", "--reset-stats"],
        env={**os.environ, "OPEN": str(int(opened)), "PYTHONUTF8": "1", "NO_PROXY": "127.0.0.1"},
        capture_output=True, text=True, encoding="utf-8", errors="replace")
    if not report.with_name(report.name + "_stats.csv").is_file():
        raise local_stand.StandError("Locust не сделал отчет:\n" + done.stderr[-1500:])
    for extra in ("stats_history", "failures", "exceptions"):          # для таблиц нужен только …_stats.csv
        report.with_name(f"{report.name}_{extra}.csv").unlink(missing_ok=True)


def matrix() -> None:
    for workers in (1, 2, 4):
        for threads in (1, 2, 4):
            print(f"процессов {workers}, потоков {threads}…", flush=True)
            address = start(workers, threads)
            locust(address, REPORTS / "matrix" / f"p{workers}_t{threads}", USERS, 2)       # разогрев: не считается
            locust(address, REPORTS / "matrix" / f"p{workers}_t{threads}", USERS, SECONDS)
    print("Отчеты в папке reports/matrix. Таблица: python -m loadtest.results ../reports/matrix в папке server")


def limit(batch: int, call_ms: float, adaptive: bool) -> None:
    address = start(batch=batch, call_ms=call_ms, adaptive=adaptive)
    name = f"call{call_ms:g}_batch{batch}" + ("a" if adaptive else "")
    steps = STEPS[1] if batch == 1 and call_ms else STEPS[32]
    for old in (REPORTS / "limit").glob(f"{name}_[0-9]*"):          # отчеты прошлого запуска этого же опыта
        old.unlink()
    locust(address, REPORTS / "limit" / f"{name}_{steps[0]}", steps[0], 2, opened=True)         # разогрев
    for rate in steps:
        print(f"{name}: {rate} запросов в секунду…", flush=True)
        locust(address, REPORTS / "limit" / f"{name}_{rate}", rate, SECONDS, opened=True)
    print("Отчеты в папке reports/limit. Таблица: python -m loadtest.results ../reports/limit в папке server")


def memory_mb(address: str) -> float:
    """Память процесса vision из его метрик (Т4.Б1.4)."""
    with one.OPENER.open(address + "/metrics", timeout=5) as answer:
        found = re.search(r"^process_resident_memory_bytes (\S+)", answer.read().decode(), re.MULTILINE)
    return float(found[1]) / 2 ** 20


def soak(minutes: float) -> None:
    """Длительное испытание: 100 запросов в секунду, раз в 10 с – запись о памяти в reports/soak.csv."""
    address = start(batch=32)
    REPORTS.mkdir(exist_ok=True)
    load = subprocess.Popen(
        [sys.executable, "-m", "locust", "-f", str(SCENARIO), "--headless", "-u", "100", "-r", "100",
         "-t", f"{minutes * 60:.0f}s", "-H", address, "--csv", str(REPORTS / "soak"), "--only-summary"],
        env={**os.environ, "OPEN": "1", "PYTHONUTF8": "1", "NO_PROXY": "127.0.0.1"},
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    began = time.monotonic()
    try:
        with open(REPORTS / "soak.csv", "w", encoding="utf-8", newline="") as file:
            table = csv.writer(file)
            table.writerow(["seconds", "memory_mb"])
            while load.poll() is None:
                table.writerow([round(time.monotonic() - began), f"{memory_mb(address):.1f}"])
                file.flush()
                time.sleep(10)
    finally:
        load.terminate()
    print("Память по времени – в reports/soak.csv")


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Нагрузочные испытания сервиса vision")
    parser.add_argument("what", choices=["build", "matrix", "limit", "soak"])
    parser.add_argument("--batch", type=int, default=1, choices=[1, 32], help="наибольший пакет, 1 – без пакетов")
    parser.add_argument("--call", type=float, default=10, help="цена вызова модели, мс")
    parser.add_argument("--adaptive", action="store_true", help="подстраивать ожидание (повышенная сложность)")
    parser.add_argument("--minutes", type=float, default=20)
    args = parser.parse_args()
    try:
        if args.what == "build":
            local_stand.build(names=("vision", "model"))
        elif args.what == "matrix":
            matrix()
        elif args.what == "limit":
            limit(args.batch, args.call, args.adaptive)
        else:
            soak(args.minutes)
    except local_stand.StandError as error:
        sys.exit(str(error))
    finally:
        if args.what != "build":
            one.remove()


if __name__ == "__main__":
    main()
