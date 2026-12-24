"""Приложение Celery сервиса vision (Т3.Б2.4): брокер, хранилище результатов, надежность, расписание.

Celery делает то, что в Т3.Б2.3 мы писали руками:
    очередь в Redis (LPUSH, BLMOVE)            -> брокер: база Redis 0, Celery сам кладет и забирает задачи
    хеш task:{id} со статусом и результатом     -> хранилище результатов: база Redis 1, AsyncResult(id).state
    цикл run() воркера, requeue_stale            -> celery -A vision.celery_app worker; acks_late
    json.dumps задачи                            -> сериализация: task_serializer = "json"

Воркер (в Docker, сервис worker в compose.yaml):
    celery -A vision.celery_app worker --loglevel INFO --concurrency 1
Расписание периодических задач (ровно одна копия, сервис beat):
    celery -A vision.celery_app beat --loglevel INFO --schedule /tmp/celerybeat-schedule
Celery официально не поддерживает Windows: воркеры и beat работают только в контейнерах. Тесты на Windows
запускают воркер внутри своего процесса в режиме solo (одна задача за раз, без ограничений времени).
"""

import logging
import time

from celery import Celery
from celery.schedules import crontab
from celery.signals import before_task_publish, task_postrun, task_prerun, worker_process_init
from celery.signals import setup_logging as celery_logging
from opentelemetry.instrumentation.celery import CeleryInstrumentor
from prometheus_client import start_http_server

from common.logs import setup_logging
from common.request_id import current_request_id
from common.tracing import setup_tracing
from config import settings
from vision import metrics

# ================================================================ З1. Приложение: брокер и хранилище результатов

app = Celery(
    "vision",
    broker=settings.celery_broker_url,             # база Redis 0: очередь задач
    backend=settings.celery_result_backend,        # база Redis 1: состояния и результаты задач
    include=["vision.tasks"],                      # модуль с задачами: воркер импортирует его при запуске
)

app.conf.update(
    task_serializer="json",                        # задача и результат – JSON: читаемо и безопасно (не pickle)
    result_serializer="json",
    accept_content=["json"],
    result_expires=24 * 3600,                      # результаты задач Redis хранит сутки (срок жизни ключа)
    result_extended=True,                          # в результате – имя задачи, аргументы и имя воркера
    # Надежность, как в Т3.Б2.3, З5: подтвердить задачу брокеру только ПОСЛЕ выполнения. Воркер упал
    # посреди задачи – она вернется в очередь и выполнится еще раз, поэтому задачи идемпотентны (З6 Т3.Б2.3).
    task_acks_late=True,
    task_reject_on_worker_lost=True,               # процесс воркера убит – задача тоже возвращается в очередь
    worker_prefetch_multiplier=1,                  # брать по одной задаче: не держать у себя чужую работу
    # Аналог requeue_stale и TASK_TIMEOUT из Т3.Б2.3: задача, которую взял пропавший воркер (контейнер убит),
    # вернется в очередь через 300 с. Должно быть больше жесткого ограничения времени и самой долгой паузы
    # повтора, иначе живая задача вернется в очередь и выполнится дважды. По умолчанию – час.
    broker_transport_options={"visibility_timeout": 300},
    broker_connection_retry_on_startup=True,       # при запуске ждать брокер, а не падать
    timezone="Asia/Novokuznetsk",                  # время расписания – местное (Кемерово)
)


@celery_logging.connect
def use_our_logging(**_):
    """Celery настраивает журнал сам, если на этот сигнал никто не подписан. Подписались – журнал наш (Т4.Б1.3)."""
    setup_logging(settings.service_name)


@worker_process_init.connect
def serve_metrics(**_):
    """Метрики воркера: http://worker:8000/metrics (Т4.Б1.4). Задачи выполняет дочерний процесс, числа копятся
    в его памяти, поэтому отвечать должен он сам. При --concurrency 2 второму процессу порта не достанется."""
    try:
        start_http_server(8000)
    except OSError as error:
        logging.getLogger("zhurnal.tasks").warning("метрики этого процесса не видны: %s", error)


# Повышенная сложность Т4.Б1.5: трасса продолжается за очередью. Отправитель кладет traceparent в заголовки задачи,
# воркер достает его и продолжает ту же трассу
CeleryInstrumentor().instrument()


@worker_process_init.connect
def trace_worker(**_):
    """Именно здесь, а не при импорте: поток, который отправляет участки, не переживает создание процесса (fork)."""
    setup_tracing(settings.service_name)


# Повышенная сложность: идентификатор запроса едет вместе с задачей. Шлюз -> vision -> очередь -> воркер

@before_task_publish.connect
def put_request_id(headers=None, **_):
    """Отправитель кладет request_id в заголовки сообщения. Задача ставит задачу – идентификатор идет дальше."""
    if headers is not None and current_request_id.get():
        headers["request_id"] = current_request_id.get()
    if headers is not None:
        headers.setdefault("sent_at", time.time())     # повышенная сложность Т4.Б1.4: когда задача встала в очередь


@task_prerun.connect
def take_request_id(task=None, **_):
    current_request_id.set(task.request.get("request_id"))


@task_postrun.connect
def clear_request_id(task=None, **_):
    sent_at = task.request.get("sent_at")
    if task.name == "vision.recognize_frame" and sent_at:
        metrics.FRAME_RESULT.observe(time.time() - sent_at)
    current_request_id.set(None)                   # следующая задача этого процесса – уже другой запрос


# ================================================================ З6. Расписание (celery beat)

app.conf.beat_schedule = {
    "purge-old-batches": {
        "task": "vision.purge_old_batches",
        "schedule": crontab(hour=3, minute=0),     # каждую ночь в 3:00
    },
}
