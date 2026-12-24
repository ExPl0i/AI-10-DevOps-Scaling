"""Сервис trips: автомобили и поездки (порт 8001).

Данные сервиса: таблицы cars, trips, idempotency_keys в схеме trips.
Части: app.py (приложение), routes.py (адреса /cars, /trips).

В Т3.Б1.1 интерфейсом модуля были функции из __all__. Теперь интерфейс сервиса – его адреса
и модели ответов: контракт виден на http://127.0.0.1:8001/docs. Другие сервисы этот пакет
не импортируют, они обращаются к нему по сети через TripsClient из common/clients.py.

Т3.Б2.2, З3 – пул соединений. Раньше каждое действие с базой открывало новое соединение (db.connect) и
закрывало его: подключение по сети, проверка пароля, запуск процесса PostgreSQL для этого соединения –
десятки миллисекунд на каждый запрос, а под нагрузкой – сотни соединений сразу. Теперь соединения
открываются один раз и переиспользуются: пул держит открытыми DB_POOL_MIN соединений и открывает новые,
только если все заняты, но не больше DB_POOL_MAX. Запрос, которому не хватило соединения, ждет свободного.

    with connect() as conn:            # соединение берется из пула, в конце блока возвращается в пул
        conn.execute("SELECT ...")

Маршруты сервиса – обычные функции (def): FastAPI выполняет их в пуле потоков, поэтому пул соединений
тоже обычный, синхронный (psycopg_pool.ConnectionPool). Для сопрограмм есть AsyncConnectionPool.

Запуск из папки server:  uvicorn trips.app:app --port 8001
"""

from contextlib import contextmanager

from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from config import settings
from db import use_module_schema

TRIP_COLUMNS = """t.id, t.car_id, c.plate AS car_plate, t.status, t.started_at, t.finished_at,
                  t.distance_km::float AS distance_km, t.note"""

# Пул создается при импорте, но не открывается (open=False): соединения открывает open_pool при старте
# приложения. Так модуль можно импортировать и без базы (тесты, документация).
pool = ConnectionPool(
    settings.database_url,
    min_size=settings.db_pool_min,
    max_size=settings.db_pool_max,
    kwargs={"row_factory": dict_row},          # строки результата – словари, как у db.connect
    timeout=10.0,                               # ждать свободного соединения не дольше 10 с, потом ошибка
    open=False,
    name="trips",
)


def open_pool() -> None:
    """Открывает пул при старте сервиса. wait=False: сервис запускается, даже если база еще не готова;
    соединения откроются, когда она ответит, а /ready до этого отвечает 503."""
    pool.open(wait=False)


def close_pool() -> None:
    """Закрывает все соединения пула при остановке сервиса."""
    pool.close()


@contextmanager
def connect(timeout: float | None = None):
    """Соединение из пула на время одного действия, в схеме и роли trips.

    В конце блока with пул подтверждает транзакцию (COMMIT) или отменяет ее при исключении (ROLLBACK)
    и возвращает соединение в пул – оно не закрывается. SET LOCAL ROLE действует до конца транзакции,
    поэтому следующий, кто возьмет это соединение, начнет с чистого листа."""
    with pool.connection(timeout=timeout) as conn:
        use_module_schema(conn, "trips")
        yield conn


def get_trip(trip_id: int) -> dict | None:
    """Поездка с номером автомобиля или None, если такой поездки нет. Только для кода этого сервиса."""
    with connect() as conn:
        return conn.execute(
            f"SELECT {TRIP_COLUMNS} FROM trips t JOIN cars c ON c.id = t.car_id WHERE t.id = %s", [trip_id]
        ).fetchone()
