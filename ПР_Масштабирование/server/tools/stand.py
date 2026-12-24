"""Готовый модуль: что запущено на стенде и как им управлять (Т4.Б2.3). Менять его не нужно.

    stand = Stand("zhurnal_proverka")
    stand.copies("vision")               запущенные копии сервиса: [Copy(name=..., version=..., health=...), ...]
    stand.scale("vision", 5)             сделать копий пять, работающие не трогать
    stand.scale("vision", 4, version)    то же, но новые копии – из образа этой версии
    stand.remove(copy)                   остановить копию: она закончит начатые запросы и удалится

Стенд описан в compose.prod.yaml, а настройки (пароль базы, адрес образов, порт) в файле не записаны. Поэтому модуль
берет их у контейнеров, которые уже работают: вводить пароль заново не нужно, и новая копия не отличается от старых.
"""

import json
import os
import pathlib
import re
import subprocess
from dataclasses import dataclass

COMPOSE_FILE = pathlib.Path(__file__).resolve().parents[1] / "compose.prod.yaml"
LABEL = "com.docker.compose"


class StandError(Exception):
    pass


@dataclass(frozen=True)
class Copy:
    name: str                                            # zhurnal_proverka-vision-2
    service: str                                         # vision
    number: int                                          # 2
    version: str                                         # тег образа: номер коммита или proverka
    health: str                                          # starting, healthy, unhealthy; нет проверки – пустая строка
    cpus: float                                          # предел процессора; 0 – без предела


def docker(*args: str, env: dict | None = None) -> str:
    done = subprocess.run(["docker", *args], env=env, capture_output=True, text=True, encoding="utf-8",
                          errors="replace")
    if done.returncode:
        raise StandError(f"docker {args[0]}: {done.stderr.strip()[-1500:]}")
    return done.stdout


class Stand:
    def __init__(self, project: str):
        self.project = project

    def inspect(self, service: str = "") -> list[dict]:
        """Подробности работающих контейнеров стенда или одного его сервиса."""
        labels = [f"{LABEL}.project={self.project}"] + ([f"{LABEL}.service={service}"] if service else [])
        found = docker("ps", "-q", *(part for label in labels for part in ("--filter", f"label={label}"))).split()
        return json.loads(docker("inspect", *found)) if found else []

    def copies(self, service: str = "") -> list[Copy]:
        """Работающие копии сервиса по порядку номеров. Без имени сервиса – все контейнеры стенда."""
        found = []
        for one in self.inspect(service):
            labels, state = one["Config"]["Labels"], one["State"]
            found.append(Copy(one["Name"].lstrip("/"), labels[f"{LABEL}.service"],
                              int(labels[f"{LABEL}.container-number"]), one["Config"]["Image"].rpartition(":")[2],
                              state.get("Health", {}).get("Status", ""), one["HostConfig"]["NanoCpus"] / 1e9))
        return sorted(found, key=lambda copy: (copy.service, copy.number))

    def settings(self, version: str = "") -> dict[str, str]:
        """Переменные для compose.prod.yaml. Версия та же, что работает, – копируются все настройки работающей копии,
        другая – только пароль, адрес образов и порт: остальное новая версия берет из своего файла."""
        running = self.inspect("vision")
        if not running:
            raise StandError(f"на стенде {self.project} нет ни одной копии vision: сначала поднимите его")
        image, _, tag = running[-1]["Config"]["Image"].rpartition(":")
        inside = dict(pair.split("=", 1) for pair in running[-1]["Config"]["Env"])
        found = {"IMAGES": image.rpartition("/")[0], "VERSION": version or tag,
                 "POSTGRES_PASSWORD": re.search(r"://[^:]+:(.*)@", inside["DATABASE_URL"]).group(1)}
        for gateway in self.inspect("gateway"):
            found["PORT"] = gateway["NetworkSettings"]["Ports"]["8000/tcp"][0]["HostPort"]
        if found["VERSION"] == tag:
            names = re.findall(r"\$\{(\w+):-", COMPOSE_FILE.read_text(encoding="utf-8"))
            found |= {name: inside[name] for name in names if name in inside}
        return found

    def compose(self, *args: str, version: str = "") -> str:
        return docker("compose", "-p", self.project, "-f", str(COMPOSE_FILE), *args,
                      env={**os.environ, **self.settings(version)})

    def scale(self, service: str, count: int, version: str = "") -> None:
        """--no-recreate: работающие копии остаются, даже если новые – другой версии; --no-deps: соседей не трогать."""
        self.compose("up", "-d", "--no-deps", "--no-recreate", "--scale", f"{service}={count}", service,
                     version=version)

    def restart(self, copy: Copy) -> None:
        """Перезапуск: две секунды на то, чтобы закончить самому, потом принудительно. Зависший сам не закончит."""
        docker("restart", "-t", "2", copy.name)

    def remove(self, copy: Copy) -> None:
        """docker stop просит процесс закончить: uvicorn не берет новых соединений и дает ответ на начатые запросы."""
        docker("stop", "-t", "15", copy.name)
        docker("rm", copy.name)
