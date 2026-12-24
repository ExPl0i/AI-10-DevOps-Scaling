"""Готовый модуль: имитация телеметрии автомобиля для задания повышенной сложности (Т3.Б2.2). Менять его не нужно.

Во время поездки автомобиль передает показания датчиков: скорость, обороты двигателя, температуру.
Настоящая передача шла бы по сети с автомобиля; здесь показания создает асинхронный генератор:

    async with contextlib.aclosing(readings(trip_id=5, count=10, interval=0.2)) as stream:
        async for reading in stream:      # следующее показание – через interval секунд
            ...                           # {"trip_id": 5, "n": 0, "speed_kmh": 42.0, "rpm": 1900, ...}

Пока генератор работает, канал датчика считается открытым: его номер поездки лежит в списке OPEN.
Блок finally убирает его оттуда, когда показания кончились, генератор закрыли (aclosing) или задачу, которая
его перебирает, отменили (отмена приходит в генератор на его await). По OPEN тест видит, закрыт ли канал
после отключения клиента (как open_streams в Т3.Б2.1, З6).
"""

import asyncio
import math
import time

OPEN: list[int] = []            # номера поездок с открытым каналом телеметрии (один номер – один канал)


def reading(trip_id: int, n: int) -> dict:
    """Показание номер n поездки trip_id. Значения повторяются: одинаковые n – одинаковые показания."""
    speed = round(40 + 20 * math.sin((n + trip_id) / 5), 1)
    return {"trip_id": trip_id, "n": n, "speed_kmh": speed, "rpm": int(800 + speed * 45),
            "engine_temp_c": round(85 + 3 * math.sin(n / 11), 1), "at": round(time.time(), 3)}


async def readings(trip_id: int, count: int = 10, interval: float = 0.2):
    """Асинхронный генератор: count показаний с паузой interval секунд перед каждым."""
    OPEN.append(trip_id)
    try:
        for n in range(count):
            await asyncio.sleep(interval)
            yield reading(trip_id, n)
    finally:
        OPEN.remove(trip_id)
