"""Повтор вызова при временном отказе (задание З3).

    result = retry(lambda: client.get("/trips/1"), attempts=3, base_delay=0.1, retry_on=(ServiceUnavailable,))

Попытка 1 – сразу. Если она закончилась исключением из retry_on, перед попыткой 2 пауза base_delay,
перед попыткой 3 пауза 2 × base_delay, перед попыткой 4 – 4 × base_delay и так далее (экспоненциальная
задержка), но не больше max_delay. Случайный разброс (jitter) умножает паузу на случайное число
от 0,5 до 1: тогда сто клиентов, которых отказ застал одновременно, не придут повторять тоже одновременно.
После последней неудачной попытки исключение передается вызывающему.

Повторять можно только то, что безопасно выполнить дважды (идемпотентные запросы): GET, PUT, DELETE.
Повтор POST /trips после потерянного ответа создаст вторую поездку.

aretry – то же для сопрограмм (Т3.Б2.2): func возвращает сопрограмму, пауза – await asyncio.sleep, поэтому
пока один запрос ждет повтора, цикл событий обслуживает остальные.

    response = await aretry(lambda: client.get("/trips/1"), attempts=3, retry_on=(ServiceUnavailable,))
"""

import asyncio
import logging
import random
import time

logger = logging.getLogger("zhurnal.retry")


def backoff(attempt: int, base_delay: float, max_delay: float = 2.0, jitter: bool = True) -> float:
    """Пауза после неудачной попытки номер attempt (с нуля): base_delay × 2^attempt, не больше max_delay,
    со случайным разбросом – умножается на число от 0,5 до 1."""
    delay = min(max_delay, base_delay * 2 ** attempt)
    return delay * random.uniform(0.5, 1.0) if jitter else delay


def retry(func, attempts: int = 3, base_delay: float = 0.1, max_delay: float = 2.0, jitter: bool = True,
          retry_on: tuple[type[BaseException], ...] = (Exception,), sleep=time.sleep):
    """Вызывает func() до attempts раз и возвращает первый успешный результат.

    retry_on   какие исключения считать временным отказом; остальные передаются сразу, без повтора
    sleep      функция паузы; тесты подставляют свою, чтобы не ждать по-настоящему
    """
    if attempts < 1:
        raise ValueError("attempts должно быть не меньше 1")
    for attempt in range(attempts):
        try:
            return func()
        except retry_on as error:
            if attempt == attempts - 1:
                raise
            pause = backoff(attempt, base_delay, max_delay, jitter)
            logger.info("попытка %d из %d не удалась (%s), повтор через %.2f с",
                        attempt + 1, attempts, error, pause)
            sleep(pause)


async def aretry(func, attempts: int = 3, base_delay: float = 0.1, max_delay: float = 2.0, jitter: bool = True,
                 retry_on: tuple[type[BaseException], ...] = (Exception,), sleep=asyncio.sleep):
    """Асинхронный retry: await func() до attempts раз. func – функция без аргументов, которая возвращает
    сопрограмму (обычно lambda: client.get(...)): сопрограмму нельзя дождаться дважды, на каждую попытку нужна новая."""
    if attempts < 1:
        raise ValueError("attempts должно быть не меньше 1")
    for attempt in range(attempts):
        try:
            return await func()
        except retry_on as error:
            if attempt == attempts - 1:
                raise
            pause = backoff(attempt, base_delay, max_delay, jitter)
            logger.info("попытка %d из %d не удалась (%s), повтор через %.2f с",
                        attempt + 1, attempts, error, pause)
            await sleep(pause)
