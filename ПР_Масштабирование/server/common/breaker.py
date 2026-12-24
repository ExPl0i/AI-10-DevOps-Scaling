"""Предохранитель (circuit breaker) – задание З4.

Предохранитель стоит перед вызовами одного соседнего сервиса и считает отказы подряд.

    замкнут (closed)       вызовы проходят; успех обнуляет счетчик отказов;
                           failure_threshold отказов подряд – предохранитель размыкается
    разомкнут (open)       вызовы не выполняются вовсе: сразу исключение CircuitOpen, сосед отдыхает;
                           через reset_timeout секунд – полуоткрыт
    полуоткрыт (half_open) пропускается одна пробная попытка: успех – замкнут, отказ – снова разомкнут
                           на reset_timeout; пока пробная попытка идет, остальные вызовы получают CircuitOpen

    breaker = CircuitBreaker(failure_threshold=5, reset_timeout=10)
    result = breaker.call(lambda: client.get("/reports"))

clock – функция текущего времени в секундах; тесты подставляют свои часы, чтобы не ждать 10 секунд.
"""

import logging
import threading
import time

logger = logging.getLogger("zhurnal.breaker")

CLOSED, OPEN, HALF_OPEN = "closed", "open", "half_open"


class CircuitOpen(Exception):
    """Предохранитель разомкнут: вызов не выполнялся."""

    def __init__(self, retry_after: float):
        self.retry_after = retry_after
        super().__init__(f"предохранитель разомкнут, следующая попытка через {retry_after:.1f} с")


class CircuitBreaker:
    def __init__(self, failure_threshold: int = 5, reset_timeout: float = 10.0, clock=time.monotonic,
                 name: str = ""):
        if failure_threshold < 1 or reset_timeout <= 0:
            raise ValueError("failure_threshold ≥ 1, reset_timeout > 0")
        self.failure_threshold, self.reset_timeout, self.clock, self.name = (
            failure_threshold, reset_timeout, clock, name)
        self.failures = 0                # отказов подряд
        self.opened_at = None            # когда разомкнулся
        self.transitions = []            # история переходов: [("closed", "open"), ...]
        self._state = CLOSED
        self._trial = False              # идет пробная попытка в полуоткрытом состоянии
        self._lock = threading.Lock()

    # ------------------------------------------------------------ состояние

    @property
    def state(self) -> str:
        """Текущее состояние. Разомкнутый предохранитель сам становится полуоткрытым по истечении reset_timeout."""
        with self._lock:
            self._check_timeout()
            return self._state

    @property
    def retry_after(self) -> float:
        """Сколько секунд осталось до пробной попытки (0, если предохранитель не разомкнут)."""
        with self._lock:
            self._check_timeout()
            if self._state != OPEN:
                return 0.0
            return max(0.0, self.opened_at + self.reset_timeout - self.clock())

    def _check_timeout(self) -> None:
        if self._state == OPEN and self.clock() - self.opened_at >= self.reset_timeout:
            self._move(HALF_OPEN)

    def _move(self, new_state: str) -> None:
        if new_state != self._state:
            self.transitions.append((self._state, new_state))
            logger.info("предохранитель %s: %s -> %s", self.name, self._state, new_state)
            self._state = new_state
        if new_state == OPEN:
            self.opened_at = self.clock()
        self._trial = False

    # ------------------------------------------------------------ решения

    def allow(self) -> bool:
        """Можно ли выполнить вызов сейчас. В полуоткрытом состоянии True получает только первый вызов."""
        with self._lock:
            self._check_timeout()
            if self._state == CLOSED:
                return True
            if self._state == HALF_OPEN and not self._trial:
                self._trial = True
                return True
            return False

    def record_success(self) -> None:
        with self._lock:
            self.failures = 0
            self._move(CLOSED)

    def record_failure(self) -> None:
        with self._lock:
            self.failures += 1
            if self._state == HALF_OPEN or self.failures >= self.failure_threshold:
                self._move(OPEN)

    def call(self, func, *args, **kwargs):
        """Выполняет func, если предохранитель пропускает вызов, и записывает результат.
        Любое исключение func считается отказом и передается дальше."""
        if not self.allow():
            raise CircuitOpen(self.retry_after)
        try:
            result = func(*args, **kwargs)
        except Exception:
            self.record_failure()
            raise
        self.record_success()
        return result
