"""Помощники тестов практической работы. Менять не нужно.

Быстрые тесты вызывают ваши функции прямо здесь, на этом компьютере: вместо сети и Docker – подставные копии и
подставной стенд. Метка docker – тест поднимает отдельный стенд zhurnal_proverka (порт 8090) из вашей папки server.
"""

import dataclasses
import http.client
import io
import json
import os
import pathlib
import random
import re
import subprocess
import sys
import threading
import time
import urllib.request

import pytest
from PIL import Image

ROOT = pathlib.Path(__file__).resolve().parents[1]
SERVER, ANSWERS = ROOT / "server", ROOT / "ответы.md"
PORT, PROJECT = 8090, "zhurnal_proverka"
sys.path[:0] = [str(SERVER), str(SERVER / "tools"), str(ROOT / "infra")]
sys.dont_write_bytecode = True

import local_stand  # noqa: E402
from stand import Copy, Stand  # noqa: E402


def pytest_collection_modifyitems(config, items):
    """Повышенная сложность – только по просьбе: pytest -m extra."""
    if "extra" not in (config.option.markexpr or ""):
        config.hook.pytest_deselected(items=[item for item in items if "extra" in item.keywords])
        items[:] = [item for item in items if "extra" not in item.keywords]


# ================================================================ Подставной стенд

class FakeStand:
    """Стенд понарошку для З2, З4 и З5. log – что с ним делали: ["+5 новая", "-1", "restart 2"].

    broken – версии, копии которых никогда не становятся готовыми; ready_after – через сколько просмотров списка
    новая копия становится healthy."""

    project = PROJECT

    def __init__(self, count: int = 3, version: str = "старая", service: str = "vision", cpus: float = 0.5,
                 broken: tuple = (), ready_after: int = 3):
        self.running = [Copy(f"{service}-{number}", service, number, version, "healthy", cpus)
                        for number in range(1, count + 1)]
        self.version, self.cpus, self.broken, self.ready_after = version, cpus, broken, ready_after
        self.log, self.age, self.fewest, self.last = [], {}, count, count

    def copies(self, service: str = "") -> list[Copy]:
        for index, copy in enumerate(self.running):
            if copy.health == "starting":
                self.age[copy.name] = self.age.get(copy.name, 0) + 1
                if self.age[copy.name] > self.ready_after:
                    self.running[index] = dataclasses.replace(
                        copy, health="unhealthy" if copy.version in self.broken else "healthy")
        return [copy for copy in self.running if service in ("", copy.service)]

    def scale(self, service: str, count: int, version: str = "") -> None:
        while len(self.running) > count:
            self.running.pop()
        while len(self.running) < count:
            self.last += 1
            self.running.append(Copy(f"{service}-{self.last}", service, self.last, version or self.version,
                                     "starting", self.cpus))
            self.log.append(f"+{self.last} {version or self.version}")
        self.count_ready()

    def remove(self, copy: Copy) -> None:
        self.running = [one for one in self.running if one.name != copy.name]
        self.log.append(f"-{copy.number}")
        self.count_ready()

    def restart(self, copy: Copy) -> None:
        self.log.append(f"restart {copy.number}")

    def compose(self, *args: str, version: str = "") -> str:
        return ""

    def count_ready(self) -> None:
        """fewest – сколько готовых копий было в худший момент."""
        self.fewest = min(self.fewest, sum(copy.health == "healthy" for copy in self.running))

    def spoil(self, number: int) -> None:
        self.running = [dataclasses.replace(copy, health="unhealthy") if copy.number == number else copy
                        for copy in self.running]


# ================================================================ Таблицы в ответы.md

def number(text: str) -> float:
    return float(text.strip().replace("\u00a0", "").replace(" ", "").replace(",", "."))


def table(header: str) -> list[list[str]]:
    """Строки таблицы файла ответы.md, первая ячейка заголовка которой начинается со слова header."""
    rows, inside = [], False
    for line in ANSWERS.read_text(encoding="utf-8").splitlines():
        cells = [cell.strip().strip("`") for cell in line.strip().strip("|").split("|")]
        if not line.lstrip().startswith("|"):
            inside = False
        elif cells[0].startswith(header):
            inside = True
        elif inside and not re.fullmatch(r"[-: ]+", cells[0] or "-"):
            rows.append(cells)
    return rows


def filled(header: str, columns: int) -> list[list[str]]:
    rows = [row for row in table(header) if len(row) >= columns and all(row[:columns])]
    if not rows:
        pytest.fail(f"таблица «{header}…» в файле ответы.md не заполнена", pytrace=False)
    return rows


# ================================================================ Стенд и нагрузка

@pytest.fixture(scope="session")
def stand():
    """Проверочный стенд из вашей папки server: три копии vision, адрес отладки открыт."""
    local_stand.delete()
    os.environ["DEBUG_HANG"] = "true"                      # и для копий, которые добавит автомасштабировщик
    try:
        local_stand.up()
        yield Stand(PROJECT)
    except local_stand.StandError as error:
        pytest.fail(str(error), pytrace=False)
    finally:
        os.environ.pop("DEBUG_HANG")
        local_stand.delete()


def camera_frame(size: tuple[int, int]) -> bytes:
    with Image.open(SERVER / "data" / "batch_20" / "frame_0001.png") as photo:
        buffer = io.BytesIO()
        photo.convert("RGB").resize(size).save(buffer, "JPEG", quality=85)
    return buffer.getvalue()


class Car:
    """Одна машина: присылает кадры на распознавание через шлюз по одному соединению."""

    def __init__(self):
        self.link = http.client.HTTPConnection("127.0.0.1", PORT, timeout=30)

    def send(self, frame: bytes) -> tuple[int | str, str]:
        """Возвращает (код ответа, X-Instance). Ответа нет – вместо кода название ошибки."""
        try:
            self.link.request("POST", "/api/classify", frame, {"Content-Type": "image/jpeg"})
            answer = self.link.getresponse()
            answer.read()
            return answer.status, answer.headers["X-Instance"]
        except (OSError, http.client.HTTPException) as error:
            self.link.close()                              # следующий кадр откроет соединение заново
            return type(error).__name__, ""


class Load:
    """Нагрузка на время блока with: rate машин, у каждой кадр в секунду, что бы сервис ни отвечал.
    codes – коды всех ответов, instances – какие копии отвечали."""

    def __init__(self, rate: int, size: tuple[int, int] = (320, 240)):
        self.rate, self.frame = rate, camera_frame(size)
        self.codes, self.instances, self.stop = [], [], threading.Event()

    def drive(self) -> None:
        car, second = Car(), time.perf_counter()
        while not self.stop.wait(max(0.0, second + random.random() - time.perf_counter())):
            code, instance = car.send(self.frame)
            self.codes.append(code)
            self.instances.append(instance)
            second += 1

    def __enter__(self) -> "Load":
        self.cars = [threading.Thread(target=self.drive) for _ in range(self.rate)]
        for car in self.cars:
            car.start()
        return self

    def __exit__(self, *_) -> None:
        self.stop.set()
        for car in self.cars:
            car.join()

    @property
    def errors(self) -> list[int | str]:
        return [code for code in self.codes if code != 200]


def container_id(name: str) -> str:
    """Первые 12 знаков номера контейнера: это и есть X-Instance."""
    return subprocess.run(["docker", "inspect", "-f", "{{.Id}}", name], capture_output=True, text=True).stdout[:12]


def health() -> dict:
    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(f"http://127.0.0.1:{PORT}/api/health",
                                                                                    timeout=10) as answer:
        return json.loads(answer.read())


def wait_for(check, seconds: float, what: str) -> float:
    """Ждет, пока check() не станет истиной. Возвращает, сколько секунд прошло."""
    began = time.monotonic()
    while not check():
        if time.monotonic() - began > seconds:
            pytest.fail(f"за {seconds} с не дождались: {what}", pytrace=False)
        time.sleep(0.5)
    return time.monotonic() - began
