"""Стенд из файлов папки server, без конвейера: быстрая проверка своей правки (с Т4.Б1.3).

    python infra/local_stand.py            собрать образы и поднять стенд zhurnal_proverka: http://localhost:8090
    python infra/local_stand.py --delete   удалить его вместе с данными

Стенд эксплуатации zhurnal_prod обновляет только конвейер. Здесь тот же compose.prod.yaml, но другое имя проекта,
другой порт и образы, собранные на этом компьютере. Так же поднимают стенд тесты заданий.
"""

import concurrent.futures
import io
import os
import pathlib
import subprocess
import sys
import tarfile

import observability
from setup import proxy_settings

SERVER = pathlib.Path(__file__).resolve().parents[1] / "server"
PROJECT, PORT, VERSION = "zhurnal_proverka", 8090, "proverka"
SERVICES = ("gateway", "trips", "vision", "reports", "notifications", "model")
SKIP = {".git", ".venv", "__pycache__", "tests", "data", "db", "docker", "loadtest", ".env"}


class StandError(Exception):
    pass


def context(folder: pathlib.Path) -> bytes:
    """Папка архивом. Права файлов такие же, как после скачивания из Git: тогда Docker узнает слои, которые уже
    собрал конвейер, и не ставит библиотеки заново."""
    def clean(item: tarfile.TarInfo) -> tarfile.TarInfo | None:
        if SKIP & set(pathlib.PurePosixPath(item.name).parts):
            return None
        item.mode, item.uid, item.gid, item.uname, item.gname = 0o755 if item.isdir() else 0o644, 0, 0, "", ""
        return item

    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w", format=tarfile.GNU_FORMAT) as archive:
        archive.add(folder, arcname=".", filter=clean)
    return buffer.getvalue()


def build(folder: pathlib.Path = SERVER, names: tuple[str, ...] = SERVICES) -> None:
    """Собирает образы zhurnal_proverka/<имя>:proverka, по три сразу."""
    proxy = [f"--build-arg={name}={value}" for name, value in proxy_settings().items()]
    whole = context(folder)

    def one(name: str) -> str:
        done = subprocess.run(["docker", "build", "--quiet", *proxy, "--build-arg", f"VERSION={VERSION}",
                               "-f", f"{name}/Dockerfile", "-t", f"{PROJECT}/{name}:{VERSION}", "-"],
                              input=whole, capture_output=True)
        return "" if done.returncode == 0 else f"образ {name}:\n{done.stderr.decode('utf-8', 'replace')[-1500:]}"

    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
        errors = [error for error in pool.map(one, names) if error]
    if errors:
        raise StandError("не собирается " + "\n".join(errors))


def compose(*args: str, folder: pathlib.Path = SERVER) -> subprocess.CompletedProcess:
    environment = {**os.environ, "IMAGES": PROJECT, "VERSION": VERSION, "PORT": str(PORT),
                   "POSTGRES_PASSWORD": "proverka-parol-2026", "DEBUG_HANG": "true"}
    return subprocess.run(["docker", "compose", "-p", PROJECT, "-f", str(folder / "compose.prod.yaml"), *args],
                          env=environment, capture_output=True, text=True, encoding="utf-8", errors="replace")


def up(folder: pathlib.Path = SERVER) -> None:
    build(folder)
    done = compose("up", "-d", "--wait", "--wait-timeout", "180", "--remove-orphans", folder=folder)
    if done.returncode:
        raise StandError("стенд не поднялся:\n" + done.stderr[-1500:]
                         + compose("logs", "--tail", "15", folder=folder).stdout[-3000:])
    observability.connect(PROJECT)                         # наблюдение не запущено – стенд работает и без него


def delete() -> None:
    observability.disconnect(PROJECT)
    compose("down", "-v", "--remove-orphans")
    observability.forget(PROJECT)                          # иначе новый стенд получит ошибки и сбои прежнего


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    if "--delete" in sys.argv:
        delete()
        return print("Проверочный стенд удален.")
    print("Сборка и запуск, около минуты…", flush=True)
    try:
        up()
    except StandError as error:
        sys.exit(str(error))
    print(f"Стенд работает: http://localhost:{PORT}/api/health")


if __name__ == "__main__":
    main()
