"""Повышенная сложность Т3.Б2.5: исходящий ящик (шаблон transactional outbox).

Проблема двойной записи. Завершение поездки – это две записи в два разных хранилища: строка в базе
PostgreSQL и событие в потоке Redis. Общей транзакции у них нет. Если Redis недоступен (или сервис упал
между двумя записями), поездка завершена, а события нет – отчет и уведомление не появятся никогда.

Решение: событие записывается в таблицу trips.outbox той же транзакцией, что и завершение поездки.
Либо сохранено и то и другое, либо ничего. Фоновый перенос (relay) берет из таблицы неотправленные
записи, добавляет их в поток и отмечает время отправки sent_at.

Гарантия – «хотя бы один раз»: если перенос отправил событие в Redis и упал до COMMIT отметки sent_at,
после перезапуска он отправит это событие еще раз с тем же event_id. Поэтому потребители идемпотентны (З2).

    with connect() as conn:
        conn.execute("UPDATE trips ...")
        save(conn, TRIPS_STREAM, event)          # в той же транзакции
    relay_once(r)                                 # сразу отправить; не получилось – отправит фоновый перенос
"""

import logging
import threading

import psycopg
import redis
from psycopg.types.json import Jsonb
from psycopg_pool import PoolTimeout

from common import events
from config import settings
from trips import connect

logger = logging.getLogger("zhurnal.trips.outbox")


def save(conn: psycopg.Connection, stream: str, event: dict) -> None:
    """Записывает событие в исходящий ящик в текущей транзакции conn."""
    conn.execute("INSERT INTO outbox (event_id, stream, payload) VALUES (%s, %s, %s)",
                 [event["event_id"], stream, Jsonb(event)])


def relay_once(r: redis.Redis, limit: int = 100) -> int:
    """Отправляет в поток неотправленные записи ящика (не больше limit) и возвращает их число.

    FOR UPDATE SKIP LOCKED: строки, которые сейчас отправляет другой перенос (вторая копия сервиса trips),
    пропускаются, а не ждут – две копии не отправят одно событие дважды. Отметка sent_at и блокировка
    живут в одной транзакции: если Redis отказал посреди отправки, исключение отменит транзакцию
    (ROLLBACK), и все записи пачки останутся неотправленными до следующей попытки."""
    with connect() as conn:
        rows = conn.execute("""SELECT id, stream, payload FROM outbox WHERE sent_at IS NULL
                               ORDER BY id LIMIT %s FOR UPDATE SKIP LOCKED""", [limit]).fetchall()
        for row in rows:
            events.publish(r, row["stream"], row["payload"])
        if rows:
            conn.execute("UPDATE outbox SET sent_at = now() WHERE id = ANY(%s)", [[row["id"] for row in rows]])
    return len(rows)


def try_relay(r: redis.Redis) -> int:
    """relay_once без исключений: отказ Redis или базы – предупреждение в журнал и 0."""
    try:
        return relay_once(r)
    except (redis.RedisError, psycopg.Error, PoolTimeout) as error:
        logger.warning("исходящий ящик: отправка отложена (%s: %s)", type(error).__name__, error)
        return 0


def run_relay(r: redis.Redis, stop: threading.Event, interval: float) -> None:
    """Фоновый перенос: пока есть что отправлять – отправляет пачками, иначе ждет interval секунд."""
    while not stop.is_set():
        if not try_relay(r):
            stop.wait(interval)


def start_relay(r: redis.Redis) -> tuple[threading.Thread, threading.Event]:
    stop = threading.Event()
    thread = threading.Thread(target=run_relay, name="outbox-relay", daemon=True,
                              args=(r, stop, settings.outbox_interval))
    thread.start()
    return thread, stop
