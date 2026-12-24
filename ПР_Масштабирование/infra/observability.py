"""Готовая программа: панель и правила из репозитория попадают в Grafana и Prometheus (с Т4.Б1.4).

    python infra/observability.py        проверить и применить файлы папки server/observability

    server/observability/prometheus/*.yml   правила: сначала их проверяет promtool, с ошибкой они не применяются
    server/observability/grafana/*.json     панели
"""

import json
import pathlib
import subprocess
import sys
import urllib.parse
import urllib.request

FOLDER = pathlib.Path(__file__).resolve().parents[1] / "server" / "observability"
PROMETHEUS, ALERTMANAGER = "http://localhost:9090", "http://localhost:9093"
JAEGER = "http://localhost:16686"
CONTAINERS = {name: f"devops_lab-{name}-1" for name in ("prometheus", "alertmanager", "grafana", "jaeger")}
INSIDE = ("prometheus", "alertmanager", "jaeger")         # кого подключать к внутренней сети стенда
RULES, DASHBOARDS = "/etc/prometheus/rules", "/var/lib/grafana/dashboards"


class ObservabilityError(Exception):
    pass


def docker(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["docker", *args], capture_output=True, text=True, encoding="utf-8", errors="replace")


def connect(project: str) -> bool:
    """Подключает Prometheus, Alertmanager и Jaeger к внутренней сети стенда. Стенда или наблюдения нет – False.

    Не наоборот: в общей сети имена trips и vision двух стендов смешались бы, и запрос ушел бы не туда."""
    done = [docker("network", "connect", "--alias", name, f"{project}_back", CONTAINERS[name]) for name in INSIDE]
    return all(one.returncode == 0 or "already exists" in one.stderr for one in done)


def disconnect(project: str) -> None:
    """Сеть, в которой кто-то есть, Docker не удалит."""
    for name in INSIDE:
        docker("network", "disconnect", "-f", f"{project}_back", CONTAINERS[name])


def forget(project: str) -> None:
    """Удаляет из Prometheus числа стенда, которого больше нет: его ошибки остались бы в окнах 5 минут и 1 час."""
    query = urllib.parse.urlencode({"match[]": f'{{project="{project}"}}'})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        opener.open(urllib.request.Request(f"{PROMETHEUS}/api/v1/admin/tsdb/delete_series?{query}", method="POST"),
                    timeout=10).close()
    except OSError:
        pass                                               # наблюдение не запущено, удалять нечего


def apply(folder: pathlib.Path = FOLDER) -> None:
    for path in sorted((folder / "grafana").glob("*.json")):
        try:
            json.loads(path.read_text(encoding="utf-8"))
        except ValueError as error:
            raise ObservabilityError(f"{path.name} – не JSON: {error}") from None
    prometheus, grafana = CONTAINERS["prometheus"], CONTAINERS["grafana"]
    docker("exec", prometheus, "rm", "-rf", "/tmp/rules")
    if docker("cp", str(folder / "prometheus"), f"{prometheus}:/tmp/rules").returncode:
        raise ObservabilityError("Prometheus не запущен: python infra/setup.py --observe")
    checked = docker("exec", prometheus, "sh", "-c", "promtool check rules /tmp/rules/*.yml")
    if checked.returncode:
        raise ObservabilityError("правила с ошибкой, оставлены прежние:\n" + (checked.stdout + checked.stderr).strip())
    docker("exec", prometheus, "sh", "-c", f"mkdir -p {RULES} && rm -f {RULES}/* && cp /tmp/rules/*.yml {RULES}/")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    opener.open(urllib.request.Request(PROMETHEUS + "/-/reload", method="POST"), timeout=10).close()
    docker("exec", "--user", "0", grafana, "mkdir", "-p", DASHBOARDS)
    if docker("cp", f"{folder / 'grafana'}/.", f"{grafana}:{DASHBOARDS}").returncode:
        raise ObservabilityError("Grafana не запущена: python infra/setup.py --observe")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    try:
        apply()
    except ObservabilityError as error:
        sys.exit(str(error))
    print("Правила и панель применены. Панель: http://localhost:3001/d/zhurnal")
