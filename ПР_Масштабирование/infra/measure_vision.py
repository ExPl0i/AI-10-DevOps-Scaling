"""Готовая программа: размер образа vision, время до готовности и память (Т4.Б2.1).

    python infra/measure_vision.py                собрать образы vision и model из папки server и измерить
    python infra/measure_vision.py --no-build     измерить образы, которые уже собраны

Запускается один контейнер без базы и соседей: они на эти три числа не влияют. После замера контейнер и его том
удаляются. Проверочный стенд zhurnal_proverka и стенд zhurnal_prod программа не трогает.
"""

import json
import re
import statistics
import subprocess
import sys
import time
import urllib.request

import local_stand

NAME = "zhurnal_zamer"
VISION, MODEL = (f"{local_stand.PROJECT}/{name}:{local_stand.VERSION}" for name in ("vision", "model"))
PHOTO = local_stand.SERVER / "data" / "batch_20" / "frame_0001.png"
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def docker(*args: str) -> str:
    done = subprocess.run(["docker", *args], capture_output=True, text=True, encoding="utf-8", errors="replace")
    if done.returncode:
        raise local_stand.StandError(f"docker {args[0]}: {done.stderr.strip()[-500:]}")
    return done.stdout.strip()


def remove() -> None:
    subprocess.run(["docker", "rm", "-f", NAME], capture_output=True)
    subprocess.run(["docker", "volume", "rm", "-f", NAME], capture_output=True)


def image_size(image: str) -> float:
    """Размер образа, МБ: столько места он занимает на диске."""
    text = docker("images", "--format", "{{.Size}}", image)
    number, unit = re.fullmatch(r"([\d.]+)([KMG]?B)", text).groups()
    return float(number) * {"B": 1e-6, "KB": 1e-3, "MB": 1, "GB": 1000}[unit]


def ask(address: str, body: bytes | None = None) -> dict:
    asked = urllib.request.Request(address, data=body, headers={"Content-Type": "image/png"} if body else {})
    with OPENER.open(asked, timeout=5) as answer:
        return json.loads(answer.read())


def start() -> tuple[str, float]:
    """Запускает контейнер. Возвращает адрес и секунды от команды docker run до ответа /ready."""
    remove()
    docker("run", "--rm", "--network", "none", "-v", f"{NAME}:/models", MODEL)
    began = time.monotonic()
    docker("run", "-d", "--name", NAME, "--cpus", "2", "-v", f"{NAME}:/models:ro", "-p", "127.0.0.1::8000", VISION)
    address = "http://" + docker("port", NAME, "8000").splitlines()[0]
    while time.monotonic() - began < 60:
        try:
            ask(address + "/ready")
            return address, time.monotonic() - began
        except OSError:
            time.sleep(0.05)
    raise local_stand.StandError("за 60 с сервис не готов:\n" + docker("logs", "--tail", "15", NAME))


def measure() -> dict:
    """{"size_mb", "ready_s", "memory_mb", "backend", "predict_ms"}; время – медиана трех запусков."""
    photo, ready = PHOTO.read_bytes(), []
    try:
        for _ in range(3):
            address, seconds = start()
            ready.append(seconds)
        times = []
        for _ in range(100):
            began = time.perf_counter()
            ask(address + "/classify", photo)
            times.append(time.perf_counter() - began)
        used = re.match(r"([\d.]+)([KMG])iB", docker("stats", "--no-stream", "--format", "{{.MemUsage}}", NAME))
        return {"backend": ask(address + "/health").get("model_backend"), "size_mb": image_size(VISION),
                "ready_s": statistics.median(ready), "predict_ms": statistics.median(times) * 1000,
                "memory_mb": float(used[1]) * {"K": 1 / 1024, "M": 1, "G": 1024}[used[2]]}
    finally:
        remove()


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    try:
        if "--no-build" not in sys.argv:
            print("Сборка образов…", flush=True)
            local_stand.build(names=("vision", "model"))
        found = measure()
    except local_stand.StandError as error:
        sys.exit(str(error))
    print("| исполнитель | образ, МБ | до готовности, с | память, МБ | ответ /classify, мс |\n"
          "| --- | --- | --- | --- | --- |")
    print(f"| {found['backend']} | {found['size_mb']:.0f} | {found['ready_s']:.1f} | {found['memory_mb']:.0f} "
          f"| {found['predict_ms']:.1f} |".replace(".", ","))


if __name__ == "__main__":
    main()
