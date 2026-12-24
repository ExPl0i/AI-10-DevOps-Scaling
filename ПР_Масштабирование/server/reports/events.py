"""Сервис reports: обработчик событий потока events:trips (Т3.Б2.5, З2).

Группа потребителей reports. Фоновый поток (reports/app.py) читает события и передает каждое функции
handle_trip_finished; вернулась без исключения – событие подтверждается (XACK), иначе остается
неподтвержденным и придет еще раз.

Доставка «хотя бы один раз»: одно событие может прийти дважды. Обработчик идемпотентный – повтор
не меняет результата. Номер события event_id записывается в таблицу processed_events в той же транзакции,
что и отчет.
"""

import logging

import reports
from db import connect

logger = logging.getLogger("zhurnal.reports.events")

GROUP = "reports"                 # группа потребителей сервиса отчетов


def already_processed(event_id: str) -> bool:
    with connect("reports") as conn:
        return conn.execute("SELECT 1 FROM processed_events WHERE event_id = %s", [event_id]).fetchone() is not None


def handle_trip_finished(event: dict) -> bool:
    """Строит отчет по событию trip.finished. Возвращает True, если отчет сохранен этим вызовом,
    и False, если событие не того типа, уже обработано или отчет построить нельзя.

    Порядок важен:
    1. Повтор (event_id уже в processed_events) – ничего не делать: соседей лишний раз не спрашиваем.
    2. Собрать отчет по сети (collect_report) – вне транзакции базы.
    3. Одной транзакцией: номер события в processed_events и сам отчет. Если номер уже есть
       (второй экземпляр того же события успел раньше), отчет не сохраняется.
    Сосед недоступен (ServiceUnavailable) – исключение выходит наружу: XACK не будет, событие повторится.
    Поездки нет или она еще идет – повторять бесполезно: событие отмечается обработанным."""
    if event.get("type") != "trip.finished":
        return False                                   # другие события сервису отчетов не нужны
    event_id = event["event_id"]
    if already_processed(event_id):
        logger.info("событие %s уже обработано: повтор пропущен", event_id)
        return False
    trip_id = int(event["trip_id"])
    try:
        report = reports.collect_report(trip_id)
    except (LookupError, ValueError) as error:
        logger.warning("событие %s: отчет по поездке %s не построен: %s", event_id, trip_id, error)
        report = None
    with connect("reports") as conn:
        inserted = conn.execute("INSERT INTO processed_events (event_id) VALUES (%s) ON CONFLICT DO NOTHING",
                                [event_id]).rowcount
        if inserted and report is not None:
            reports.save_report(conn, report)
    return bool(inserted) and report is not None
