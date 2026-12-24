"""Начало занятия: код этой работы попадает в ваш репозиторий zhurnal с историей прошлых занятий.

    python infra/start.py

Папка server становится копией вашего репозитория на новой ветке karkas-<номер>, а готовый код занятия – одним
коммитом поверх вашей ветки main. Ветка отправляется в Forgejo. Дальше обычный путь: запрос на слияние, зеленый
конвейер, слияние в main. Репозитория еще нет (вы не делали прошлые работы) – скрипт создаст его и отправит main.
"""

import pathlib
import sys

from lab import Lab, LabError, git

REPO = "zhurnal"
SERVER = pathlib.Path(__file__).resolve().parents[1] / "server"


def start(lab: Lab, folder: pathlib.Path = SERVER, repo: str = REPO) -> str:
    if (folder / ".git").exists():
        raise LabError("папка server уже связана с репозиторием: скрипт запускается один раз")
    code, branches = lab.api("GET", f"/repos/{lab.user}/{repo}/branches?limit=50")
    names = {branch["name"] for branch in branches or []} if code == 200 else set()
    page = f"{lab.url}/{lab.user}/{repo}"
    address = page.replace("://", f"://{lab.user}:{lab.token}@") + ".git"      # ключ не сохраняется в настройках Git

    git(folder, "init", "-q", "-b", "main")
    git(folder, "remote", "add", "origin", page.replace("://", f"://{lab.user}@") + ".git")
    git(folder, "config", "http.proxy", "")
    if "main" in names:
        git(folder, "fetch", "-q", address, "+refs/heads/main:refs/remotes/origin/main", hide=lab.token)
        git(folder, "update-ref", "refs/heads/main", "refs/remotes/origin/main")
        git(folder, "reset", "-q")                                             # файлы занятия остаются как есть
        author = git(folder, "log", "-1", "--format=%an%n%ae", "main").splitlines()
        branch = next(f"karkas-{number}" for number in range(1, 100) if f"karkas-{number}" not in names)
        git(folder, "switch", "-q", "-c", branch)
    else:
        lab.create_repo(repo)
        author, branch = [lab.user, f"{lab.user}@example.com"], "main"
    git(folder, "config", "user.name", author[0])
    git(folder, "config", "user.email", author[1])
    git(folder, "add", "-A")
    git(folder, "commit", "-q", "-m", "Готовый код занятия")
    git(folder, "push", "-q", address, branch, hide=lab.token)
    git(folder, "update-ref", f"refs/remotes/origin/{branch}", branch)
    git(folder, "branch", "-q", f"--set-upstream-to=origin/{branch}", branch)
    return f"{page}/compare/main...{branch}" if branch != "main" else page


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    try:
        link = start(Lab.load())
    except LabError as error:
        sys.exit(str(error))
    print(f"Код занятия отправлен. Откройте страницу и создайте запрос на слияние:\n{link}" if "compare" in link
          else f"Создан репозиторий, код отправлен в main: {link}")
