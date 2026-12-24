"""События «Бортового журнала» в потоке Redis Streams (Т3.Б2.5).

Задача говорит «сделай» и адресована одному исполнителю (очередь Celery, Т3.Б2.4). Событие говорит
«случилось»: сервис поездок сообщает, что поездка завершена, и не знает, кто и что с этим сделает.
Отчет строит сервис reports, уведомление пишет сервис notifications, завтра появится третий подписчик –
сервис поездок для этого менять не придется.

Поток (stream) – журнал событий в Redis: записи только добавляются в конец, у каждой номер вида
1764300000000-0 (миллисекунды и порядковый номер). Читатели объединяются в группы потребителей:
    каждая группа получает каждое событие               reports и notifications – две группы
    внутри группы событие достается одному потребителю    две копии reports не построят отчет дважды
    событие, выданное потребителю, ждет подтверждения     пока нет XACK, оно в списке неподтвержденных (PEL)

Команды Redis и функции этого модуля:
    XADD        publish        добавить событие в поток (З1)
    XGROUP      ensure_group   создать группу потребителей (З2)
    XREADGROUP  read_new       новые события для потребителя группы, номер «>» (З2)
    XACK        ack            подтвердить: событие обработано (З2)
    XREADGROUP  read_pending   свои неподтвержденные события, номер «0» – после перезапуска (З4)
    XAUTOCLAIM  claim_stale    забрать себе события, которые давно ждут у другого потребителя (З4)

Цикл потребителя run_consumer и запуск его в фоновом потоке start_consumer – готовые.

    r = redis.Redis.from_url(settings.redis_url, decode_responses=True)
    publish(r, TRIPS_STREAM, make_event("trip.finished", trip_id=5, distance_km=7.5))
"""

import datetime
import logging
import socket
import threading
import time
import uuid

import redis
from opentelemetry import trace

tracer = trace.get_tracer("zhurnal.events")
logger = logging.getLogger("zhurnal.events")

TRIPS_STREAM = "events:trips"     # поток событий сервиса поездок
MAXLEN = 10_000                   # сколько последних событий хранит поток (примерно)


def make_event(event_type: str, **fields) -> dict[str, str]:
    """Событие – словарь строк: поля записи потока Redis бывают только строками.
    event_id – уникальный номер события: по нему потребитель узнает повтор (З2, З4).
    occurred_at – когда событие случилось. Даты переводятся в ISO 8601, остальное – в str."""
    def text(value) -> str:
        return value.isoformat() if isinstance(value, (datetime.datetime, datetime.date)) else str(value)

    event = {"type": event_type, "event_id": uuid.uuid4().hex,
             "occurred_at": datetime.datetime.now(datetime.timezone.utc).isoformat()}
    event.update({name: text(value) for name, value in fields.items() if value is not None})
    return event


def redis_client(url: str, timeout: float = 2.0) -> redis.Redis:
    """Клиент Redis для событий: ответы – строки, отказ соединения – исключение через timeout секунд."""
    return redis.Redis.from_url(url, decode_responses=True, socket_connect_timeout=timeout,
                                socket_timeout=timeout + 10, health_check_interval=30)


# ================================================================ З1. Публикация

def publish(r: redis.Redis, stream: str, event: dict, maxlen: int = MAXLEN) -> str:
    """Добавляет событие в конец потока и возвращает номер записи.

    Поток не должен расти бесконечно: храним примерно maxlen последних событий. Слово «примерно»
    (approximate=True, в Redis – MAXLEN ~) разрешает Redis обрезать поток целыми блоками: это намного
    быстрее точной обрезки, а лишняя сотня старых записей никому не мешает."""
    return r.xadd(stream, event, maxlen=maxlen, approximate=True)


# ================================================================ З2. Группа потребителей

def ensure_group(r: redis.Redis, stream: str, group: str) -> None:
    """Создает группу потребителей, если ее еще нет.

    id="0": группа получит все события, которые уже лежат в потоке. С id="$" она увидела бы только
    события, добавленные после создания группы, и пропустила бы поездки, завершенные, пока сервис
    отчетов ни разу не запускался. mkstream=True: если потока еще нет, создать пустой.
    Группа уже есть – Redis отвечает ошибкой BUSYGROUP; для нас это не ошибка."""
    try:
        r.xgroup_create(stream, group, id="0", mkstream=True)
    except redis.ResponseError as error:
        if "BUSYGROUP" not in str(error):
            raise


def read_new(r: redis.Redis, stream: str, group: str, consumer: str, count: int = 10,
             block_ms: int | None = 1000) -> list[tuple[str, dict]]:
    """Новые события для потребителя consumer группы group: список пар (номер записи, поля).

    Номер «>» значит «события, которые еще никому в группе не выдавались». Выданное событие попадает
    в список неподтвержденных этого потребителя и ждет XACK. block_ms – сколько ждать, если новых нет
    (None – не ждать); дождались пустоты – пустой список."""
    answer = r.xreadgroup(group, consumer, {stream: ">"}, count=count, block=block_ms)
    return answer[0][1] if answer else []


def ack(r: redis.Redis, stream: str, group: str, *message_ids: str) -> int:
    """Подтверждает события: группа больше не выдаст их никому. Возвращает число подтвержденных."""
    if not message_ids:
        return 0
    return r.xack(stream, group, *message_ids)


# ================================================================ З4. Неподтвержденные события

def read_pending(r: redis.Redis, stream: str, group: str, consumer: str, count: int = 100) -> list[tuple[str, dict]]:
    """Свои неподтвержденные события: выданы этому потребителю раньше, но XACK не было
    (сервис упал посреди обработки или обработчик выбросил исключение).

    Тот же XREADGROUP, но с номером «0» вместо «>»: Redis отдает не новые события, а историю
    неподтвержденных событий этого потребителя с самого начала. Если событие за это время удалили
    из потока (обрезка MAXLEN), вместо полей придет None или пустой словарь."""
    answer = r.xreadgroup(group, consumer, {stream: "0"}, count=count)
    return answer[0][1] if answer else []


def claim_stale(r: redis.Redis, stream: str, group: str, consumer: str, min_idle_ms: int,
                count: int = 100) -> list[tuple[str, dict]]:
    """Забирает себе события, которые дольше min_idle_ms миллисекунд ждут подтверждения у других
    потребителей группы, и возвращает их. Так копия сервиса доделывает работу упавшей копии,
    которая уже не вернется (контейнер пересоздан – у него новое имя, Т3.Б1.5).

    XAUTOCLAIM просматривает список неподтвержденных с номера «0-0» и переписывает подходящие события
    на consumer. Ответ: [номер, с которого продолжать просмотр, события, удаленные номера]."""
    answer = r.xautoclaim(stream, group, consumer, min_idle_time=min_idle_ms, start_id="0-0", count=count)
    return [(message_id, fields) for message_id, fields in answer[1] if fields]


# ================================================================ Готовое: цикл потребителя

def consumer_name() -> str:
    """Имя потребителя в группе – имя компьютера: в контейнере его задает Docker, у копий оно разное."""
    return socket.gethostname()


def handle_messages(r: redis.Redis, stream: str, group: str, handler, messages) -> int:
    """Передает события обработчику по одному. Обработчик вернулся без исключения – XACK.
    Исключение – событие остается неподтвержденным, цикл попробует его еще раз (read_pending).
    Возвращает число подтвержденных событий."""
    done = 0
    for message_id, fields in messages:
        if not fields:                                 # событие удалено из потока обрезкой: обрабатывать нечего
            ack(r, stream, group, message_id)
            continue
        try:
            # обработка события – своя трасса (Т4.Б1.5): запрос, который завершил поездку, ответа уже дождался
            with tracer.start_as_current_span(f"event {fields.get('type')}", kind=trace.SpanKind.CONSUMER):
                handler(fields)
        except Exception as error:  # любая ошибка обработчика: повторить позже
            logger.warning("%s: событие %s %s не обработано, повторим позже: %s: %s", group, message_id,
                           fields.get("type"), type(error).__name__, error)
            continue
        ack(r, stream, group, message_id)
        done += 1
    return done


def run_consumer(r: redis.Redis, stream: str, group: str, consumer: str, handler, stop: threading.Event, *,
                 block_ms: int = 1000, claim_idle_ms: int = 30_000, retry_every: float = 5.0) -> None:
    """Цикл потребителя: работает, пока не установлено событие stop (threading.Event).

    1. Создать группу (ensure_group). Redis еще не отвечает – ждать и пробовать снова.
    2. Сначала свои неподтвержденные события (read_pending): их выдали до перезапуска сервиса.
    3. Дальше по кругу: новые события (read_new), а раз в retry_every секунд – свои неудачные
       (read_pending) и чужие зависшие дольше claim_idle_ms (claim_stale).
    Отказ Redis не останавливает цикл: предупреждение в журнал, пауза 1 с, следующая попытка."""
    started = False
    last_check = 0.0
    while not stop.is_set():
        try:
            if not started:
                ensure_group(r, stream, group)
                handle_messages(r, stream, group, handler, read_pending(r, stream, group, consumer))
                started, last_check = True, time.monotonic()
                logger.info("%s: потребитель %s читает поток %s", group, consumer, stream)
            if time.monotonic() - last_check >= retry_every:
                last_check = time.monotonic()
                handle_messages(r, stream, group, handler, read_pending(r, stream, group, consumer))
                handle_messages(r, stream, group, handler, claim_stale(r, stream, group, consumer, claim_idle_ms))
            handle_messages(r, stream, group, handler, read_new(r, stream, group, consumer, block_ms=block_ms))
        except redis.RedisError as error:
            logger.warning("%s: Redis недоступен (%s: %s), пробуем снова через 1 с", group, type(error).__name__, error)
            stop.wait(1.0)


def start_consumer(r: redis.Redis, stream: str, group: str, handler, consumer: str | None = None,
                   **options) -> tuple[threading.Thread, threading.Event]:
    """Запускает run_consumer в фоновом потоке. Возвращает поток и событие остановки:
        thread, stop = start_consumer(r, TRIPS_STREAM, "reports", handle_trip_finished)
        ...
        stop.set(); thread.join()
    Обработчик выполняется в этом фоновом потоке, а не в цикле событий FastAPI: ему можно
    ходить в базу и в соседние сервисы обычными (блокирующими) вызовами."""
    stop = threading.Event()
    thread = threading.Thread(target=run_consumer, name=f"consumer-{group}", daemon=True,
                              args=(r, stream, group, consumer or consumer_name(), handler, stop), kwargs=options)
    thread.start()
    return thread, stop
