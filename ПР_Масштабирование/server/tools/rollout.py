"""Поочередное обновление сервиса vision: новая копия рядом, дождаться готовности, убрать одну старую (Т4.Б2.3, З5).

    python tools/rollout.py НОВАЯ_ВЕРСИЯ                             стенд zhurnal_proverka
    python tools/rollout.py НОВАЯ_ВЕРСИЯ --project zhurnal_prod      так вызывает конвейер
    python tools/rollout.py --count --project zhurnal_prod           сколько копий сейчас (не меньше трех)

docker compose up с новой версией остановил бы все копии сразу и запустил бы новые. Пока они загружают модель,
отвечать было бы некому.
"""

import argparse
import sys
import time

from stand import Copy, Stand, StandError

SERVICE, MINIMUM = "vision", 3
READY_SECONDS = 60.0                                     # сколько ждать готовности новой копии
SETTLE_SECONDS = 4.0                                     # за это время шлюз дважды обновит список копий


class RolloutError(Exception):
    pass


# ================================================================ З5. Поочередное обновление

def wait_ready(stand: Stand, name: str, seconds: float = READY_SECONDS) -> bool:
    """Ждет, пока копия станет healthy. False – за seconds секунд не стала, стала unhealthy или пропала."""
    # TODO З5: каждые полсекунды смотреть на состояние копии, пока оно starting и время не вышло
    raise NotImplementedError("З5: ожидания готовности еще нет")


def replace_one(stand: Stand, old: Copy, version: str) -> Copy:
    """Меняет одну старую копию на новую. Копий все время не меньше, чем было. Новая не готова – исключение."""
    # TODO З5: добавить копию версии version, дождаться готовности, подождать SETTLE_SECONDS, убрать старую
    # TODO З5: новая не готова – убрать ее и вызвать RolloutError
    raise NotImplementedError("З5: замены копии еще нет")


def rollout(stand: Stand, version: str, say=print) -> int:
    """Меняет все старые копии по одной. Возвращает, сколько поменял."""
    # TODO З5: prepare, затем replace_one для каждой копии другой версии; о каждой замене сообщить: say(...)
    # Повышенная сложность: при ошибке вернуть уже замененные копии и только потом передать ошибку дальше
    raise NotImplementedError("З5: обновления еще нет")


# ================================================================ Готовая часть

def prepare(stand: Stand, version: str) -> None:
    """Таблицы и файл модели новой версии: одноразовые задачи, от которых зависит vision."""
    stand.compose("up", "--no-deps", "vision-tables", "model", version=version)


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Поочередное обновление vision")
    parser.add_argument("version", nargs="?", default="")
    parser.add_argument("--project", default="zhurnal_proverka", help="имя стенда")
    parser.add_argument("--count", action="store_true", help="только напечатать число копий")
    args = parser.parse_args()
    stand = Stand(args.project)
    if args.count:
        return print(max(MINIMUM, len(stand.copies(SERVICE))))
    if not args.version:
        parser.error("нужна версия: тег нового образа")
    started = time.monotonic()
    try:
        changed = rollout(stand, args.version, lambda text: print(text, flush=True))
    except (RolloutError, StandError) as error:
        sys.exit(f"Обновление остановлено: {error}")
    print(f"обновлено копий: {changed}, за {time.monotonic() - started:.0f} с")


if __name__ == "__main__":
    main()
