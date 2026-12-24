"""Первичная настройка учебного стенда одной командой. Нужны только Python 3.12 и запущенный Docker.

    python infra/setup.py            поднять стенд (повторный запуск ничего не портит)
    python infra/setup.py --observe  поднять стенд и средства наблюдения (с Т4.Б1.3)
    python infra/setup.py --status   адрес, имя и пароль, состояние контейнеров
    python infra/setup.py --stop     остановить стенд, данные остаются
    python infra/setup.py --delete   удалить стенд вместе с репозиториями и историей конвейера

Что делает скрипт:
    1. собирает образ заданий zhurnal-ci:1;
    2. запускает Forgejo и заводит пользователя student со случайным паролем;
    3. копирует в Forgejo готовые действия конвейера (checkout, cache, upload-artifact);
    4. регистрирует и запускает исполнителя конвейера;
    5. с параметром --observe запускает средства наблюдения.
Имя, пароль и ключ доступа лежат в домашней папке, в файле .devops_lab/lab.json. Он один на все занятия темы:
на следующем занятии setup.py из новой папки продолжит работать с тем же стендом.
"""

import argparse
import concurrent.futures
import json
import os
import pathlib
import secrets
import subprocess
import sys
import time
import urllib.error
import urllib.request

import observability

INFRA = pathlib.Path(__file__).resolve().parent
STATE = pathlib.Path.home() / ".devops_lab" / "lab.json"        # одно на все занятия темы
OFFLINE = STATE.parent / "offline"        # архив темы для работы без интернета: Т4.Общие_материалы/offline.py
URL = "http://localhost:3000"
GRAFANA, LOKI = "http://localhost:3001", "http://localhost:3100"
USER = "student"
CI_IMAGE = "zhurnal-ci:1"
# имя в нашем Forgejo -> откуда копируется
ACTIONS = {
    "checkout": "https://data.forgejo.org/actions/checkout",
    "cache": "https://data.forgejo.org/actions/cache",
    "upload-artifact": "https://data.forgejo.org/forgejo/upload-artifact",
}


# Имена, к которым контейнеры обращаются напрямую, мимо прокси
DIRECT = "localhost,127.0.0.1,forgejo,runner,db,redis,gateway,trips,vision,reports,notifications,jaeger"


def proxy_settings() -> dict[str, str]:
    """Прокси сети класса из переменных HTTP_PROXY и HTTPS_PROXY компьютера. Прокси нет – пустой словарь.
    Адрес 127.0.0.1 изнутри контейнера – это сам контейнер, поэтому он заменяется именем компьютера."""
    found = {}
    for name in ("HTTP_PROXY", "HTTPS_PROXY"):
        value = os.environ.get(name) or os.environ.get(name.lower())
        if value:
            for local in ("//127.0.0.1", "//localhost"):
                value = value.replace(local, "//host.docker.internal")
            found[name] = found[name.lower()] = value
    if found:
        found["NO_PROXY"] = found["no_proxy"] = DIRECT
    if OFFLINE.exists():                       # библиотеки раздает контейнер на этом же компьютере, прокси не нужен
        found = dict.fromkeys(("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy"), "")
        found.update(PIP_INDEX_URL="http://host.docker.internal:3141/simple", PIP_TRUSTED_HOST="host.docker.internal")
    return found


def say(text: str) -> None:
    print(text, flush=True)


def docker(*args: str, check: bool = True, quiet: bool = True) -> str:
    result = subprocess.run(["docker", *args], capture_output=quiet, text=True, encoding="utf-8", errors="replace")
    if check and result.returncode:
        sys.exit(f"Команда docker {' '.join(args[:4])} … завершилась с ошибкой:\n{(result.stderr or '')[-2000:]}")
    return (result.stdout or "").strip()


def compose(*args: str, **options) -> str:
    return docker("compose", "-f", str(INFRA / "compose.yaml"), *args, **options)


def forgejo(*args: str, check: bool = True) -> str:
    return compose("exec", "-T", "--user", "git", "forgejo", "forgejo", *args, check=check)


def api(method: str, path: str, token: str, body: dict | None = None, timeout: float = 30.0):
    """Запрос к программному интерфейсу Forgejo. Возвращает (код, ответ)."""
    request = urllib.request.Request(f"{URL}/api/v1{path}", method=method,
                                     data=json.dumps(body).encode() if body is not None else None,
                                     headers={"Authorization": f"token {token}", "Content-Type": "application/json"})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))      # мимо прокси: адрес местный
    try:
        with opener.open(request, timeout=timeout) as response:
            text = response.read()
            return response.status, json.loads(text) if text else None
    except urllib.error.HTTPError as error:
        return error.code, error.read().decode("utf-8", "replace")


def load_state() -> dict:
    return json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else {}


def save_state(state: dict) -> None:
    STATE.parent.mkdir(exist_ok=True)
    STATE.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


def ensure_user(state: dict) -> None:
    """Пользователь student – владелец стенда. Ключ доступа проверяется: стенд могли удалить и создать заново."""
    if state.get("token") and api("GET", "/user", state["token"])[0] == 200:
        return
    password = state.get("password") or secrets.token_urlsafe(12)
    created = forgejo("admin", "user", "create", "--admin", "--username", USER, "--password", password,
                      "--email", f"{USER}@example.com", "--must-change-password=false", check=False)
    if "has been successfully created" not in created:
        forgejo("admin", "user", "change-password", "--username", USER, "--password", password,
                "--must-change-password=false")
    token = forgejo("admin", "user", "generate-access-token", "--username", USER, "--raw",
                    "--token-name", f"setup-{int(time.time())}", "--scopes", "all")
    state.update(url=URL, user=USER, password=password, token=token.splitlines()[-1].strip())
    save_state(state)


def copy_action(name: str, source: str, token: str) -> str:
    """Копирует хранилище действия в наш Forgejo контейнером zhurnal-ci: в нем есть Git.
    Если загружен архив темы, берется файл actions/<имя>.bundle из него."""
    bundles = OFFLINE / "actions"
    bundle = bundles / f"{name}.bundle"
    origin = f"/bundles/{name}.bundle" if bundle.exists() else source
    target = f"http://{USER}:{token}@forgejo:3000/actions/{name}.git"
    script = (f"git clone -q --bare {origin} /tmp/a.git && cd /tmp/a.git "
              f"&& git push -q {target} HEAD:refs/heads/main --tags")
    environment = [f"--env={key}={value}" for key, value in proxy_settings().items()]
    mount = ["-v", f"{bundles}:/bundles:ro"] if bundle.exists() else []
    result = subprocess.run(["docker", "run", "--rm", "--network", "devops_lab", *environment, *mount, CI_IMAGE,
                             "sh", "-c", script], capture_output=True, text=True, encoding="utf-8", errors="replace")
    return "" if result.returncode == 0 else result.stderr.replace(token, "***")[-600:]


def ensure_actions(token: str) -> None:
    api("POST", "/orgs", token, {"username": "actions", "visibility": "public"})       # уже есть – не ошибка
    missing = {}
    for name, source in ACTIONS.items():
        api("POST", "/orgs/actions/repos", token, {"name": name, "default_branch": "main"})
        api("PATCH", f"/repos/actions/{name}", token, {"has_actions": False})          # свои проверки действий не нужны
        code, tags = api("GET", f"/repos/actions/{name}/tags?limit=1", token)
        if code != 200 or not tags:
            missing[name] = source
    if not missing:
        return
    say(f"   копируются: {', '.join(missing)}")
    with concurrent.futures.ThreadPoolExecutor() as pool:                              # все сразу, а не по очереди
        errors = list(pool.map(lambda item: copy_action(*item, token), missing.items()))
    for name, error in zip(missing, errors, strict=True):
        if error:
            sys.exit(f"Не удалось скопировать действие {name}. Проверьте интернет и запустите скрипт еще раз.\n{error}")


def write_env(state: dict) -> None:
    """Файл .env для compose.yaml и настройки прокси для контейнеров заданий."""
    proxy = proxy_settings()
    lines = [f"RUNNER_UUID={state.get('runner_uuid', '')}"]
    lines += [f"LAB_{name}={proxy.get(name, '')}" for name in ("HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY")]
    (INFRA / ".env").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (INFRA / "runner" / "job.env").write_text("".join(f"{k}={v}\n" for k, v in proxy.items()), encoding="utf-8")


def ensure_runner(state: dict) -> None:
    secret = state.setdefault("runner_secret", secrets.token_hex(20))
    answer = forgejo("forgejo-cli", "actions", "register", "--name", "lab", "--secret", secret, "--keep-labels")
    state["runner_uuid"] = answer.splitlines()[-1].strip()
    save_state(state)
    (INFRA / "runner" / "token").write_text(secret, encoding="ascii")
    write_env(state)


def wait_for(name: str, url: str, timeout: float = 90.0) -> None:
    """Ждет, пока служба наблюдения ответит кодом 200."""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with opener.open(url, timeout=3) as answer:
                if answer.status == 200:
                    return
        except OSError:                                    # еще не слушает порт или отвечает 503
            pass
        time.sleep(1)
    sys.exit(f"{name} не отвечает: {url}. Журнал: docker compose -p devops_lab logs {name.lower()}")


def start_observe() -> None:
    compose("--profile", "observe", "up", "-d", "loki", "alloy", "prometheus", "alertmanager", "grafana", "jaeger")
    wait_for("Loki", LOKI + "/ready")
    wait_for("Grafana", GRAFANA + "/api/health")
    wait_for("Prometheus", observability.PROMETHEUS + "/-/ready")
    wait_for("Alertmanager", observability.ALERTMANAGER + "/-/ready")
    wait_for("Jaeger", observability.JAEGER + "/")
    observability.connect("zhurnal_proverka")
    if not observability.connect("zhurnal_prod"):
        say("   стенда zhurnal_prod еще нет: после первого выпуска повторите эту команду")
    if observability.FOLDER.exists():
        try:
            observability.apply()
        except observability.ObservabilityError as error:
            say(f"   правила и панель не применены: {error}")


def status(state: dict) -> None:
    found = compose("--profile", "*", "ps", "--format", "table {{.Service}}\t{{.Status}}", check=False)
    say(found or "Стенд не запущен.")
    if state:
        say(f"\nForgejo:  {URL}\nимя:      {state.get('user')}\nпароль:   {state.get('password')}")
    say(f"Grafana:  {GRAFANA}  (работает после setup.py --observe, пароль не нужен)")
    say(f"Jaeger:   {observability.JAEGER}  (тоже после --observe)")


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Учебный стенд Темы 4")
    for flag in ("observe", "status", "stop", "delete"):
        parser.add_argument(f"--{flag}", action="store_true")
    args = parser.parse_args()
    state = load_state()
    if args.status:
        return status(state)
    if args.stop:
        compose("--profile", "*", "stop")
        return say("Стенд остановлен, данные на месте.")
    if args.delete:
        compose("--profile", "*", "down", "-v")
        for path in (STATE, INFRA / ".env", INFRA / "runner" / "token", INFRA / "runner" / "job.env"):
            path.unlink(missing_ok=True)
        return say("Стенд удален.")

    started = time.monotonic()
    say("1. Образ заданий конвейера")
    if OFFLINE.exists():
        say("   взят из архива темы: " + str(OFFLINE))
    else:
        build_args = [f"--build-arg={name}={value}" for name, value in proxy_settings().items()]
        docker("build", "-q", *build_args, "-t", CI_IMAGE, str(INFRA / "ci-image"))
    say("2. Forgejo")
    write_env(state)
    compose("up", "-d", "--wait", "forgejo")
    ensure_user(state)
    say("3. Готовые действия")
    ensure_actions(state["token"])
    say("4. Исполнитель конвейера")
    ensure_runner(state)
    compose("up", "-d", "runner")
    if args.observe:
        say("5. Наблюдение: Loki, Alloy, Prometheus, Alertmanager, Grafana, Jaeger")
        start_observe()
    say(f"Готово за {time.monotonic() - started:.0f} с.\n")
    status(state)


if __name__ == "__main__":
    main()
