"""Пакетирование на лету (Т4.Б2.2, З3): снимки одновременных запросов проходят через модель одним вызовом.

    batcher = Batcher(run, size=32, wait_ms=5)      run – функция: (n, 3, 32, 32) -> (n, 8), как у исполнителя
    batcher.start()                                 запустить сборщик пакетов (нужен работающий цикл событий)
    logits = await batcher.submit(image)            один снимок (1, 3, 32, 32) -> его строка ответа, (8,)

Как это работает. Запрос кладет снимок в очередь и ждет. Сборщик один: он берет первый снимок, ждет остальных
не дольше wait_ms, но не больше size снимков, и вызывает модель один раз на весь пакет. Пока модель считает,
в очереди копятся снимки следующего пакета.

Когда это полезно. У вызова модели есть постоянная цена: переслать данные на видеокарту, дождаться ответа другого
компьютера. Пакет платит ее один раз на всех. Цена этого – ожидание: одиночный снимок ждет попутчиков зря.
"""

import asyncio
import contextlib

import numpy as np

from vision import metrics


class Batcher:
    def __init__(self, run, size: int, wait_ms: float, adaptive: bool = False):
        self.run, self.size, self.limit_ms, self.adaptive = run, size, wait_ms, adaptive
        self.wait_ms = wait_ms                            # меняется только при adaptive=True
        self.queue: asyncio.Queue = asyncio.Queue()       # пары (снимок, future): во future придет ответ
        self.worker: asyncio.Task | None = None

    def start(self) -> None:
        self.worker = asyncio.create_task(self.work(), name="batcher")

    async def close(self) -> None:
        if self.worker is not None:
            self.worker.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self.worker

    # ================================================================ З3. Пакетирование

    async def submit(self, image: np.ndarray) -> np.ndarray:
        """Поставить снимок в очередь и дождаться его строки ответа."""
        future = asyncio.get_running_loop().create_future()
        self.queue.put_nowait((image, future))
        return await future

    async def collect(self) -> list[tuple[np.ndarray, asyncio.Future]]:
        """Следующий пакет: первый снимок ждем сколько угодно, остальные – не дольше wait_ms и не больше size."""
        batch = [await self.queue.get()]
        with contextlib.suppress(TimeoutError):
            async with asyncio.timeout(self.wait_ms / 1000):
                while len(batch) < self.size:
                    batch.append(await self.queue.get())
        return batch

    async def work(self) -> None:
        """Бесконечный цикл сборщика: собрать пакет, вызвать модель в отдельном потоке, раздать ответы."""
        while True:
            batch = await self.collect()
            metrics.observe_batch(len(batch))
            try:
                answers = await asyncio.to_thread(self.run, np.concatenate([image for image, _ in batch]))
            except Exception as error:                    # ошибку получат все, кто был в пакете, а сборщик живет
                answers = [error] * len(batch)
            for (_, future), answer in zip(batch, answers, strict=True):
                if future.done():                         # клиент ушел, не дождавшись: ответ уже не нужен
                    continue
                if isinstance(answer, Exception):
                    future.set_exception(answer)
                else:
                    future.set_result(answer)
            if self.adaptive:
                self.wait_ms = next_wait(self.wait_ms, len(batch), self.limit_ms)


# ================================================================ Повышенная сложность

def next_wait(wait_ms: float, got: int, limit_ms: float) -> float:
    """Сколько ждать попутчиков в следующий раз. got – сколько снимков было в пакете.

    Попутчиков не нашлось – ждать вдвое меньше, а меньше 0,1 мс – не ждать совсем. Нашлись – прибавить десятую
    часть предела, но не больше предела. Одиночные запросы быстро перестают ждать зря."""
    if got <= 1:
        return wait_ms / 2 if wait_ms / 2 >= 0.1 else 0.0
    return min(limit_ms, wait_ms + limit_ms / 10)
