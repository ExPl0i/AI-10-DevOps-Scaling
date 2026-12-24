"""Готовый модуль: соединение с базой данных и создание таблиц. Менять его не нужно.

Им пользуются сервисы trips, vision, reports и notifications (Т3.Б2.5). Сервер базы один, но у каждого сервиса
своя схема и своя роль (занятие Т3.Б1.1, задание З5). Шлюз с базой не работает. Настройки – в config.py.

Соединение на время одного действия:

    with connect("trips") as conn:
        conn.execute("SELECT ...")

В конце блока with изменения подтверждаются (COMMIT), при исключении отменяются (ROLLBACK),
соединение закрывается. Строки результата приходят словарями: {"id": 1, "plate": "А001АА42", ...}.

Схема сервиса. Если в базе есть схема с именем сервиса (trips, vision, reports),
соединение переключается на нее и на роль сервиса:

    SET LOCAL ROLE trips_svc;  SET LOCAL search_path = trips

Слово LOCAL значит «до конца транзакции», то есть до конца блока with. После этого запрос
SELECT * FROM cars читает таблицу trips.cars, а к таблицам других схем у роли trips_svc нет прав:
PostgreSQL ответит «permission denied for schema vision». Роли trips_svc, vision_svc,
reports_svc, notifications_svc создает скрипт db/setup.sql (вариант А) или docker/initdb/01_init.sql (вариант Б).

Важное правило для сервисов: не держать соединение открытым во время запроса к другому сервису.
Сначала прочитать или записать свое и закрыть блок with, потом идти по сети: иначе медленный сосед
держит открытой транзакцию в базе.

Команды из папки server:
    python db.py init-db           создать таблицы в рабочей базе zhurnal (те, что уже есть, не меняются)
    python db.py reset-db          удалить все таблицы с данными и создать заново
    ключ --test                    то же в тестовой базе zhurnal_test (тесты пересоздают ее сами)
"""

import pathlib
import sys
from contextlib import contextmanager

import psycopg
from psycopg import sql
from psycopg.rows import dict_row

from config import BASE_DIR, settings

MODULES = ("trips", "vision", "reports", "notifications")    # сервисы с данными; у каждого своя схема и роль


@contextmanager
def connect(module: str | None = None):
    """Соединение с базой. module – имя сервиса ("trips", "vision", "reports", "notifications") или None
    (владелец базы)."""
    if module is not None and module not in MODULES:
        raise ValueError(f"неизвестный модуль {module!r}: ожидается одно из {', '.join(MODULES)}")
    if not settings.database_url:
        raise RuntimeError("Не задана строка подключения DATABASE_URL. На компьютере ее берут из файла .env, "
                           "в контейнере – из параметров docker run --env-file .env.docker или -e DATABASE_URL=...")
    with psycopg.connect(settings.database_url, row_factory=dict_row) as conn:
        if module is not None:
            use_module_schema(conn, module)
        yield conn


def use_module_schema(conn: psycopg.Connection, module: str) -> None:
    """Если в базе есть схема модуля, переключает соединение на роль <модуль>_svc и на эту схему."""
    found = conn.execute("SELECT to_regnamespace(%s) IS NOT NULL AS found", [module]).fetchone()["found"]
    if not found:
        return                                   # до задания З5: схема public
    role = f"{module}_svc"
    try:
        conn.execute(sql.SQL("SET LOCAL ROLE {}").format(sql.Identifier(role)))
    except psycopg.Error as error:
        raise RuntimeError(
            f"Не удалось переключиться на роль {role}: {error.diag.message_primary}. Роли модулей создает "
            "db\\db_setup.bat (вариант А) или первый запуск контейнера (вариант Б, docker compose down -v, "
            "затем docker compose up -d).") from None
    conn.execute(sql.SQL("SET LOCAL search_path = {}").format(sql.Identifier(module)))


def schema_files() -> list[pathlib.Path]:
    """Файлы схемы по порядку: schema.sql монолита (если он еще есть), затем schema.sql модулей."""
    files = [BASE_DIR / "schema.sql"] + [BASE_DIR / name / "schema.sql" for name in MODULES]
    return [path for path in files if path.is_file()]


def init_db(url: str) -> list[str]:
    """Выполняет файлы схемы от имени владельца базы (роль zhurnal). Возвращает их имена."""
    done = []
    with psycopg.connect(url) as conn:
        for path in schema_files():
            conn.execute(path.read_text(encoding="utf-8"))
            done.append(path.relative_to(BASE_DIR).as_posix())
    return done


def reset_db(url: str) -> list[str]:
    """Удаляет все таблицы «Бортового журнала» (и в public, и в схемах модулей) и создает их заново.
    Данные пропадают. Нужно, когда поменялась схема (задания З4 и З5): команда CREATE TABLE IF NOT EXISTS
    таблицу, которая уже есть, не меняет."""
    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute("DROP SCHEMA IF EXISTS trips, vision, reports, notifications CASCADE")
        conn.execute("DROP TABLE IF EXISTS public.reports, public.detections, public.frames, "
                     "public.trips, public.cars CASCADE")
    return init_db(url)


if __name__ == "__main__":
    command, test = sys.argv[1:2], "--test" in sys.argv
    url, name = (settings.test_database_url, "zhurnal_test") if test else (settings.database_url, "zhurnal")
    if not url:
        sys.exit(f"Не задана строка подключения к базе {name}: DATABASE_URL (или TEST_DATABASE_URL) в .env "
                 "или в окружении")
    if command in (["init-db"], ["reset-db"]):
        files = (init_db if command == ["init-db"] else reset_db)(url)
        print(f"База {name}:", ", ".join(files) or "файлов схемы нет")
    else:
        print("Команды: python db.py init-db | python db.py reset-db (все данные удаляются); "
              "ключ --test – то же для тестовой базы")
