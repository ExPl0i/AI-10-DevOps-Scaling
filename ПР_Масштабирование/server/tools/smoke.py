"""Готовая программа: быстрая проверка системы через шлюз («дымовой тест»). Менять ее не нужно.

Запускается на компьютере, в контейнере профиля test или внутри шлюза, если программу передать на вход Python:
    python tools/smoke.py http://127.0.0.1:8000
    docker compose --profile test run --rm smoke
    docker compose exec -T gateway python - http://127.0.0.1:8000 < tools/smoke.py
Второй параметр – ожидаемая версия (Т4.Б1.2): python tools/smoke.py http://127.0.0.1:8080 <номер коммита>

Проверяет, что шлюз отвечает, все сервисы живы, модель загружена и список автомобилей читается.
Код завершения 0 – система работает, 1 – нет (причина печатается). Только стандартная библиотека Python:
программе не нужен образ с библиотеками, хватает python:3.12.16-slim.
"""

import json
import sys
import time
import urllib.error
import urllib.request

# без прокси: Docker передает в контейнеры настройки прокси компьютера, а шлюз – во внутренней сети
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def get(url: str) -> tuple[int, dict | list | None]:
    try:
        with OPENER.open(url, timeout=5) as response:
            return response.status, json.loads(response.read() or b"null")
    except urllib.error.HTTPError as error:
        return error.code, None


def check(base: str, version: str = "") -> list[str]:
    """Список проблем; пустой – все в порядке."""
    problems = []
    status, health = get(base + "/api/health")
    if status != 200 or not isinstance(health, dict):
        return [f"/api/health ответил {status}"]
    for name, state in health.get("services", {}).items():
        if state != "ok":
            problems.append(f"сервис {name}: {state}")
    if version:
        for name, found in {"gateway": health.get("version"), **health.get("versions", {})}.items():
            if found != version:
                problems.append(f"{name}: работает версия {found}, а ожидалась {version}")
    if not health.get("model_version"):
        problems.append("модель не загружена (model_version пустой)")
    status, _ = get(base + "/api/cars")
    if status != 200:
        problems.append(f"/api/cars ответил {status}")
    return problems


def main() -> int:
    base = (sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000").rstrip("/")
    version = sys.argv[2] if len(sys.argv) > 2 else ""
    deadline = time.monotonic() + 15                    # система может еще подниматься
    while True:
        try:
            problems = check(base, version)
        except (urllib.error.URLError, OSError) as error:
            problems = [f"шлюз {base} не отвечает: {error}"]
        if not problems or time.monotonic() > deadline:
            break
        time.sleep(1)
    if problems:
        print("СИСТЕМА НЕ РАБОТАЕТ:", "; ".join(problems))
        return 1
    print(f"система работает: {base}" + (f", версия {version}" if version else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
