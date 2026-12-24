"""Задачи Celery сервиса vision (Т3.Б2.4). Их выполняют воркеры: celery -A vision.celery_app worker.

    recognize_frame(frame_id)        З1, З4  распознать снимок; ограничение времени
    finish_batch(results, batch_id)  З5      итог пакета: вызывается один раз, когда готовы все снимки
    rebuild_report(trip_id)          З3      попросить сервис отчетов пересчитать отчет; повторы при отказах
    purge_old_batches()              З6      удалить пакеты старше суток; запускает beat по расписанию

Пакет снимков (vision/batches.py, З2) – это аккорд (chord): группа задач recognize_frame, а когда все они
закончены – цепочка finish_batch | rebuild_report.

Важное правило аккорда: если хоть одна задача группы закончилась исключением, итоговая задача не вызывается
совсем, и отчета не будет. Поэтому recognize_frame не бросает исключений из-за плохого снимка или превышения
времени, а возвращает результат с полем "error": для Celery задача выполнена, для пакета снимок – с ошибкой.
"""

import logging
from collections import Counter

from celery.exceptions import SoftTimeLimitExceeded
from celery.result import GroupResult

from common.clients import ServiceUnavailable
from config import settings
from db import connect
from vision import metrics, recognition
from vision.celery_app import app

log = logging.getLogger("zhurnal.tasks")

REPORT_RETRIES = 4                 # З3: всего попыток – 5 (первая и четыре повтора)


class ReportRefused(Exception):
    """Сервис отчетов отказал по делу (404 – поездки нет, 409 – поездка еще идет): повтор не поможет."""


# ================================================================ З1, З4. Распознать снимок

@app.task(name="vision.recognize_frame",
          soft_time_limit=settings.task_soft_limit,      # З4: через столько секунд в задаче – SoftTimeLimitExceeded
          time_limit=settings.task_hard_limit)           # З4: через столько – процесс воркера убивается
def recognize_frame(frame_id: int) -> dict:
    """Распознает снимок и записывает результат в базу. Возвращает
    {"frame_id", "label", "label_name", "confidence", "model_version"} или {"frame_id", "error"}.

    Испорченный снимок и отсутствующий снимок – постоянные ошибки: повтор даст то же самое. Превышение
    мягкого ограничения времени – тоже итог задачи («ошибка по времени»), а не падение воркера."""
    try:
        answer = recognition.recognize(frame_id)
    except SoftTimeLimitExceeded:
        metrics.observe_failure("timeout")
        log.warning("снимок %s: превышено время %s с", frame_id, settings.task_soft_limit,
                    extra={"event": "frame_timeout", "frame_id": frame_id})
        return {"frame_id": frame_id, "error": f"превышено время: больше {settings.task_soft_limit:g} с"}
    except (ValueError, LookupError) as error:
        log.warning("снимок %s: %s", frame_id, error)
        return {"frame_id": frame_id, "error": f"{type(error).__name__}: {error}"}
    return {"frame_id": frame_id, **answer}


# ================================================================ З5. Итог пакета

@app.task(name="vision.finish_batch")
def finish_batch(results: list[dict], batch_id: int) -> dict:
    """Итоговая задача аккорда: Celery вызывает ее один раз, когда закончены все задачи группы, и передает
    первым аргументом список их результатов (в том же порядке, что снимки). Записывает итог пакета в базу.
    Повторный вызов записывает те же числа: задача идемпотентна."""
    failed = sum(1 for result in results if "error" in result)
    done = len(results) - failed
    signs = Counter(result["label_name"] for result in results if "error" not in result)
    with connect("vision") as conn:
        conn.execute("UPDATE batches SET done = %s, failed = %s, finished_at = now() WHERE id = %s",
                     [done, failed, batch_id])
    log.info("пакет %s готов: распознано %d, с ошибкой %d", batch_id, done, failed,
             extra={"event": "batch_finished", "batch_id": batch_id, "done": done, "failed": failed})
    return {"batch_id": batch_id, "done": done, "failed": failed, "signs": dict(signs)}


# ================================================================ З3. Отчет с повторами

@app.task(name="vision.rebuild_report", bind=True, max_retries=REPORT_RETRIES)
def rebuild_report(self, trip_id: int) -> dict:
    """Просит сервис отчетов пересчитать отчет по поездке (POST /reports/{trip_id}): в нем теперь снимки пакета.

    Временный отказ (нет соединения, тайм-аут, ответ 5xx – исключение ServiceUnavailable) – повтор через
    retry_delay, 2 × retry_delay, 4 × retry_delay… секунд: соседу дают время подняться, а не добивают его
    запросами. После REPORT_RETRIES повторов – задача FAILURE с последней ошибкой.
    Отказ по делу (404, 409: build_report вернул None) – сразу FAILURE: повтор даст тот же ответ.
    POST /reports/{id} можно повторять: отчет пересчитывается, а не добавляется второй раз."""
    try:
        report = recognition.reports.build_report(trip_id)
    except ServiceUnavailable as error:
        delay = settings.retry_delay * 2 ** self.request.retries
        log.warning("отчет по поездке %s: %s; попытка %d, повтор через %.1f с",
                    trip_id, error, self.request.retries + 1, delay)
        raise self.retry(exc=error, countdown=delay) from error
    if report is None:
        raise ReportRefused(f"сервис отчетов отказал: поездки {trip_id} нет или она еще идет")
    return {"trip_id": trip_id, "frames": report["frames"]}


# ================================================================ З6. Очистка по расписанию

@app.task(name="vision.purge_old_batches")
def purge_old_batches(keep_hours: float | None = None) -> int:
    """Удаляет пакеты, созданные больше keep_hours часов назад (по умолчанию batch_keep_hours, сутки):
    строку пакета в базе и результаты его задач в хранилище Celery. Снимки и результаты распознавания
    остаются – у снимков только очищается номер пакета. Возвращает число удаленных пакетов.
    Повторный запуск ничего не ломает: удалять уже нечего."""
    hours = settings.batch_keep_hours if keep_hours is None else keep_hours
    with connect("vision") as conn:
        old = conn.execute("SELECT id, group_id FROM batches WHERE created_at < now() - make_interval(secs => %s)",
                           [hours * 3600]).fetchall()
        ids = [row["id"] for row in old]
        if ids:
            conn.execute("UPDATE frames SET batch_id = NULL WHERE batch_id = ANY(%s)", [ids])
            conn.execute("DELETE FROM batches WHERE id = ANY(%s)", [ids])
    for row in old:
        group = GroupResult.restore(row["group_id"], app=app) if row["group_id"] else None
        if group is not None:
            group.forget()                         # результаты задач группы в базе Redis 1
            group.delete()                         # и сама сохраненная группа (forget ее не удаляет)
    log.info("удалено пакетов старше %g ч: %d", hours, len(ids))
    return len(ids)
