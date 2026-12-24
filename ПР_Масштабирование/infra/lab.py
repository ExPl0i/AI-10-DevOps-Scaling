"""Работа с Forgejo учебного стенда из Python: репозитории, отправка кода, ожидание конвейера, журналы.
Готовый модуль: им пользуются тесты занятий и tools/export_run.py. Нужна только стандартная библиотека.

    lab = Lab.load()                                  # адрес и ключ доступа, которые записал setup.py
    lab.create_repo("proba")
    sha = lab.push(folder, "proba", message="первый коммит")
    run = lab.wait_run("proba", sha)                  # ждет, пока конвейер закончится
    run.status                                        # "success" или "failure"
    run.jobs                                          # {"lint": "success", "test": "failure"}
    run.log("test")                                   # журнал задания
    run.seconds("test")                               # сколько оно шло
"""

import dataclasses
import datetime
import json
import os
import pathlib
import re
import shutil
import subprocess
import tempfile
import time
import urllib.error
import urllib.request

INFRA = pathlib.Path(__file__).resolve().parent
STATE = pathlib.Path.home() / ".devops_lab" / "lab.json"        # создает setup.py, одно на все занятия темы
FINISHED = {"success", "failure", "cancelled", "skipped"}
IGNORED = shutil.ignore_patterns(".git", "__pycache__", ".venv", ".pytest_cache", ".ruff_cache", ".env", ".coverage",
                                 "htmlcov", ".service_*.log")


class LabError(RuntimeError):
    """Стенд не поднят или отвечает не то, что ожидалось."""


@dataclasses.dataclass
class Run:
    lab: "Lab"
    repo: str
    id: int
    status: str
    title: str
    url: str
    job_ids: dict[str, int]
    jobs: dict[str, str]
    sha: str = ""

    def raw_log(self, job: str) -> tuple[int, bytes]:
        return self.lab.request("GET", f"/repos/{self.lab.user}/{self.repo}/actions/jobs/{self.job_ids[job]}/logs")

    def seconds(self, job: str) -> float:
        """Сколько секунд шло задание: разница отметок времени первой и последней строк журнала."""
        _, text = self.raw_log(job)
        moments = re.findall(rb"^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)", text, re.MULTILINE)
        if not moments:
            return 0.0
        first, last = (datetime.datetime.fromisoformat(moment.decode()) for moment in (moments[0], moments[-1]))
        return (last - first).total_seconds()

    def log(self, job: str, tail: int | None = None) -> str:
        """Журнал задания без отметок времени в начале строк."""
        code, text = self.raw_log(job)
        if code != 200:
            return f"(журнал задания {job} недоступен, код {code})"
        lines = [line.split(" ", 1)[-1] for line in text.decode("utf-8", "replace").splitlines()]
        return "\n".join(lines[-tail:] if tail else lines)

    def artifacts(self) -> list[str]:
        code, answer = self.lab.api("GET", f"/repos/{self.lab.user}/{self.repo}/actions/runs/{self.id}/artifacts")
        if code != 200:
            return []
        items = answer.get("artifacts", answer) if isinstance(answer, dict) else answer
        return [item["name"] for item in items or []]


class Lab:
    def __init__(self, url: str, user: str, token: str):
        self.url, self.user, self.token = url.rstrip("/"), user, token
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))      # адрес местный: мимо прокси

    @classmethod
    def load(cls, path: pathlib.Path = STATE) -> "Lab":
        if not path.exists():
            raise LabError("учебный стенд не настроен: выполните python infra/setup.py")
        state = json.loads(path.read_text(encoding="utf-8"))
        lab = cls(state["url"], state["user"], state["token"])
        try:
            code, _ = lab.api("GET", "/user")
        except OSError as error:
            raise LabError(f"Forgejo не отвечает по адресу {lab.url} ({error}): "
                           "выполните python infra/setup.py") from None
        if code != 200:
            raise LabError(f"Forgejo не принял ключ доступа (код {code}): выполните python infra/setup.py")
        return lab

    # ------------------------------------------------------------ запросы

    def request(self, method: str, path: str, body: dict | None = None, timeout: float = 30.0) -> tuple[int, bytes]:
        request = urllib.request.Request(f"{self.url}/api/v1{path}", method=method,
                                         data=json.dumps(body).encode() if body is not None else None,
                                         headers={"Authorization": f"token {self.token}",
                                                  "Content-Type": "application/json"})
        try:
            with self._opener.open(request, timeout=timeout) as response:
                return response.status, response.read()
        except urllib.error.HTTPError as error:
            return error.code, error.read()

    def api(self, method: str, path: str, body: dict | None = None):
        code, text = self.request(method, path, body)
        try:
            return code, json.loads(text) if text else None
        except ValueError:
            return code, text.decode("utf-8", "replace")

    # ------------------------------------------------------------ репозитории

    def create_repo(self, name: str) -> None:
        code, answer = self.api("POST", "/user/repos", {"name": name, "default_branch": "main"})
        if code not in (201, 409):
            raise LabError(f"репозиторий {name} не создан: {code} {answer}")

    def delete_repo(self, name: str) -> None:
        self.api("DELETE", f"/repos/{self.user}/{name}")

    def set_secret(self, repo: str, name: str, value: str) -> None:
        code, answer = self.api("PUT", f"/repos/{self.user}/{repo}/actions/secrets/{name}", {"data": value})
        if code not in (201, 204):
            raise LabError(f"секрет {name} не записан: {code} {answer}")

    def secrets(self, repo: str) -> set[str]:
        """Имена секретов репозитория. Значения Forgejo не отдает никому."""
        code, answer = self.api("GET", f"/repos/{self.user}/{repo}/actions/secrets?limit=50")
        return {item["name"] for item in answer or []} if code == 200 else set()

    def image_tags(self, repo: str, name: str) -> set[str]:
        """Теги образа <repo>/<name> в реестре Forgejo."""
        package, tags = f"{repo}/{name}", set()
        for page in range(1, 100):
            code, answer = self.api("GET", f"/packages/{self.user}?type=container&q={package}&limit=50&page={page}")
            if code != 200 or not answer:
                break
            tags |= {item["version"] for item in answer if item["name"] == package}
        return {tag for tag in tags if not tag.startswith("sha256:")}

    def push(self, folder: pathlib.Path, repo: str, message: str = "проверка", branch: str = "main",
             edit=None) -> str:
        """Отправляет копию папки одним коммитом и возвращает его номер. Сама папка и ее .git не меняются.
        edit(копия) – функция, которая вносит в копию правку: например, ошибку для проверки конвейера."""
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temporary:
            copy = pathlib.Path(temporary) / "repo"
            shutil.copytree(folder, copy, ignore=IGNORED)
            if edit:
                edit(copy)
            git(copy, "init", "-q", "-b", branch)
            git(copy, "add", "-A")
            git(copy, "-c", "user.name=tests", "-c", "user.email=tests@example.com", "commit", "-qm", message)
            address = self.url.replace("://", f"://{self.user}:{self.token}@") + f"/{self.user}/{repo}.git"
            git(copy, "push", "-q", "--force", address, branch, hide=self.token)
            return git(copy, "rev-parse", "HEAD").strip()

    # ------------------------------------------------------------ конвейер

    def runs(self, repo: str) -> list[dict]:
        code, answer = self.api("GET", f"/repos/{self.user}/{repo}/actions/runs?limit=50")
        return (answer or {}).get("workflow_runs") or [] if code == 200 else []

    def read_run(self, repo: str, run: dict) -> Run:
        _, answer = self.api("GET", f"/repos/{self.user}/{repo}/actions/runs/{run['id']}/jobs")
        jobs = answer.get("jobs", []) if isinstance(answer, dict) else answer or []
        return Run(self, repo, run["id"], run["status"], run.get("title", ""), run.get("html_url", ""),
                   {job["name"]: job["id"] for job in jobs}, {job["name"]: job["status"] for job in jobs},
                   run.get("commit_sha", ""))

    def dispatch(self, repo: str, workflow: str, inputs: dict[str, str], timeout: float = 300.0) -> Run:
        """Ручной запуск конвейера (кнопка «Запустить рабочий процесс») и ожидание его конца."""
        before = {run["id"] for run in self.runs(repo)}
        code, answer = self.api("POST", f"/repos/{self.user}/{repo}/actions/workflows/{workflow}/dispatches",
                                {"ref": "main", "inputs": inputs})
        if code not in (200, 201, 204):
            raise LabError(f"конвейер {workflow} не запускается вручную: {code} {answer}")
        began = time.monotonic()
        while time.monotonic() - began < timeout:
            new = [run for run in self.runs(repo) if run["id"] not in before]
            if new and new[0]["status"] in FINISHED:
                return self.read_run(repo, new[0])
            time.sleep(1.0)
        raise LabError(f"конвейер {workflow} не закончился за {timeout:.0f} с")

    def wait_run(self, repo: str, sha: str, timeout: float = 600.0, start_timeout: float = 20.0) -> Run:
        """Ждет конвейер коммита sha. Конвейер не появился за start_timeout секунд – LabError."""
        began = time.monotonic()
        while time.monotonic() - began < timeout:
            found = [run for run in self.runs(repo) if run.get("commit_sha") == sha]
            if found and all(run["status"] in FINISHED for run in found):
                return self.read_run(repo, found[0])
            if not found and time.monotonic() - began > start_timeout:
                raise LabError("после отправки коммита конвейер не запустился: проверьте папку .forgejo/workflows "
                               "и раздел on: в файле конвейера")
            time.sleep(1.0)
        raise LabError(f"конвейер не закончился за {timeout:.0f} с")


def git(folder: pathlib.Path, *args: str, hide: str = "") -> str:
    """Команда git без прокси и без вопросов о пароле. Ошибка – LabError, секрет hide в тексте закрывается."""
    environment = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never"}
    result = subprocess.run(["git", "-c", "http.proxy=", "-c", "credential.helper=", "-c", "core.autocrlf=false",
                             "-c", "credential.provider=generic", *args],
                            cwd=folder, capture_output=True, text=True, encoding="utf-8", errors="replace",
                            env=environment)
    if result.returncode:
        text = f"git {' '.join(args)}: {result.stderr[-800:]}"
        raise LabError(text.replace(hide, "***") if hide else text)
    return result.stdout
