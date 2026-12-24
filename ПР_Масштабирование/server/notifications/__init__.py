"""Сервис notifications: уведомления о завершенных поездках (порт 8004, Т3.Б2.5).

Данные сервиса: таблица notifications в схеме notifications. Части: events.py (обработчик события
trip.finished, З3), routes.py (адрес /notifications), app.py (приложение и фоновый потребитель событий).

Сервис узнает о поездках только из потока events:trips (своя группа потребителей notifications).
Сервис поездок о нем не знает: его можно добавить в систему или выключить, не меняя trips ни строчкой.
Число знаков «Стоп» берется у сервиса vision (GET /trips/{id}/stats): в событии его нет.
Настоящий сервис отправил бы уведомление в мессенджер; учебный записывает текст в таблицу.

Запуск из папки server:  uvicorn notifications.app:app --port 8004
"""

from common.clients import VisionClient
from config import settings

STOP = "Стоп"

vision = VisionClient(settings.vision_url, timeout=5.0, attempts=3, balance=True)


def km(value) -> str:
    """Расстояние для текста уведомления: 7.5 -> «7,5», 12.0 -> «12»."""
    return f"{float(value):g}".replace(".", ",")
