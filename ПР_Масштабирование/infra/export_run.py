"""Журнал конвейера для сдачи работы: файл «журнал_конвейера.md» рядом с ЗАДАНИЯ.md.

    python infra/export_run.py              репозиторий zhurnal
    python infra/export_run.py proekt       другой репозиторий

В журнале – последние десять запусков, время заданий последнего законченного запуска, конец журнала упавших
заданий, защита ветки main и запросы на слияние. Паролей и ключей в нем нет.
"""

import datetime
import pathlib
import sys

from lab import FINISHED, Lab, LabError

SIGNS = {"success": "зеленый", "failure": "красный", "skipped": "пропущено", "cancelled": "отменен"}


def report(lab: Lab, repo: str) -> str:
    base = f"/repos/{lab.user}/{repo}"
    runs = lab.runs(repo)
    if not runs:
        raise LabError(f"в репозитории {repo} нет ни одного запуска конвейера")
    lines = [f"# Журнал конвейера: {repo}", "", f"Записан {datetime.datetime.now():%d.%m.%Y %H:%M}.", "",
             "## Последние запуски", "", "| № | Событие | Ветка | Коммит | Название | Итог |",
             "| --- | --- | --- | --- | --- | --- |"]
    lines += [f"| {run['index_in_repo']} | {run['event']} | {run['prettyref']} | {run['commit_sha'][:7]} "
              f"| {run['title']} | {SIGNS.get(run['status'], run['status'])} |" for run in runs[:10]]

    done = next((run for run in runs if run["status"] in FINISHED), None)
    if done:
        run = lab.read_run(repo, done)
        lines += ["", f"## Запуск {done['index_in_repo']}", "", "| Задание | Итог | Время, с |", "| --- | --- | --- |"]
        lines += [f"| {job} | {SIGNS.get(state, state)} | {run.seconds(job):.0f} |" for job, state in run.jobs.items()]
        lines += ["", f"Артефакты: {', '.join(run.artifacts()) or 'нет'}."]
        for job, state in run.jobs.items():
            if state == "failure":
                lines += ["", f"### Конец журнала задания {job}", "", "```", run.log(job, tail=30), "```"]

    _, rules = lab.api("GET", f"{base}/branch_protections")
    lines += ["", "## Защита ветвей", ""]
    for rule in rules or []:
        direct = "разрешена" if rule["enable_push"] else "запрещена"
        lines.append(f"- `{rule['rule_name']}`: прямая отправка {direct}, обязательные проверки: "
                     f"{', '.join(rule['status_check_contexts'] or []) or 'нет'}")
    _, pulls = lab.api("GET", f"{base}/pulls?state=all&limit=20")
    lines += ["", "## Запросы на слияние", ""]
    for pull in pulls or []:
        state = "принят" if pull["merged"] else "открыт" if pull["state"] == "open" else "закрыт"
        lines.append(f"- №{pull['number']} «{pull['title']}»: {state}")
    return "\n".join(lines) + "\n"


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    repo = sys.argv[1] if len(sys.argv) > 1 else "zhurnal"
    try:
        text = report(Lab.load(), repo)
    except LabError as error:
        sys.exit(str(error))
    target = pathlib.Path(__file__).resolve().parents[1] / "журнал_конвейера.md"
    target.write_text(text, encoding="utf-8")
    print(f"Записан файл {target}")


if __name__ == "__main__":
    main()
