"""Сторож: перезапускает зависшие контейнеры стенда (Т4.Б2.3, З2).

    python tools/watchdog.py                             стенд zhurnal_proverka, остановить – Ctrl+C
    python tools/watchdog.py --project zhurnal_prod      стенд эксплуатации

Политика restart: unless-stopped работает, только если процесс завершился. Зависший процесс жив: Docker пометит
контейнер unhealthy и больше ничего не сделает. Перезапускает его эта программа.
"""

import argparse
import sys
import time

from stand import Copy, Stand

EVERY = 2.0                                              # как часто смотреть на контейнеры, с
REST = 60.0                                              # не перезапускать ту же копию чаще, с


# ================================================================ З2. Сторож

def choose(copies: list[Copy], restarted: dict[str, float], now: float) -> Copy | None:
    """Кого перезапустить сейчас: одну копию в состоянии unhealthy или никого (None).

    Одну за раз: если unhealthy все копии, скорее всего, дело не в них, а в перегрузке или в базе, и одновременный
    перезапуск оставил бы систему совсем без копий. restarted – когда копию перезапускали в прошлый раз: пока не прошло
    REST секунд, ее не трогают, иначе копия с испорченным файлом перезапускалась бы без остановки."""
    # TODO З2: первая копия unhealthy, которую не перезапускали последние REST секунд
    raise NotImplementedError("З2: выбор копии еще не написан")


def watch(stand: Stand, restarted: dict[str, float]) -> Copy | None:
    """Один проход: посмотреть, выбрать, перезапустить. Возвращает перезапущенную копию или None."""
    # TODO З2: выбрать среди всех контейнеров стенда, записать время в restarted, перезапустить
    raise NotImplementedError("З2: проход сторожа еще не написан")


# ================================================================ Готовый цикл

def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Сторож стенда")
    parser.add_argument("--project", default="zhurnal_proverka", help="имя стенда")
    stand, restarted = Stand(parser.parse_args().project), {}
    print(f"сторож смотрит за стендом {stand.project}, остановить – Ctrl+C", flush=True)
    while True:
        copy = watch(stand, restarted)
        if copy is not None:
            print(f"{time.strftime('%H:%M:%S')}  {copy.name} не отвечает, перезапущен", flush=True)
        time.sleep(EVERY)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
