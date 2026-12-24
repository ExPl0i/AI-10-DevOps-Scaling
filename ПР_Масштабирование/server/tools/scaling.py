"""Решение автомасштабировщика: сколько копий нужно (Т4.Б2.3, З3). Здесь только арифметика, без Docker и Prometheus.

Формула та же, что у автомасштабировщика Kubernetes (HorizontalPodAutoscaler):

    нужно копий = округлить вверх(сейчас копий × метрика / цель)
"""

TOLERANCE = 0.1                                          # отклонение от цели до 10 % не считается


# ================================================================ З3. Сколько копий нужно

def decide(current: int, metric: float | None, target: float, minimum: int, maximum: int,
           tolerance: float = TOLERANCE) -> int:
    """Сколько копий нужно при такой метрике. Метрики нет (None) или она рядом с целью – столько же, сколько сейчас.
    Ответ всегда от minimum до maximum."""
    # TODO З3: формула с округлением вверх, допуск, пределы
    raise NotImplementedError("З3: формулы еще нет")


class Stabilizer:
    """Окно стабилизации: добавлять копии сразу, убирать – только если за последние window секунд ни разу не
    понадобилось больше."""

    def __init__(self, window: float):
        self.window = window
        self.history: list[tuple[float, int]] = []       # (когда, сколько копий было нужно)

    def choose(self, now: float, current: int, wanted: int) -> int:
        """Запоминает решение и возвращает, сколько копий сделать сейчас."""
        # TODO З3: записать решение, забыть старше окна, вернуть наибольшее
        raise NotImplementedError("З3: окна стабилизации еще нет")
