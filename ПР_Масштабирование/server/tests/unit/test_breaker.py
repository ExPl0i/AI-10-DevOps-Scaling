"""Предохранитель: замкнут, разомкнут, полуоткрыт. Часы подставные, ждать по-настоящему не нужно."""

import pytest

from common.breaker import CLOSED, HALF_OPEN, OPEN, CircuitBreaker, CircuitOpen


class Clock:
    now = 0.0

    def __call__(self):
        return self.now


def broken():
    raise ConnectionError("сосед не отвечает")


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def opened(clock):
    """Предохранитель после трех отказов подряд."""
    breaker = CircuitBreaker(failure_threshold=3, reset_timeout=10.0, clock=clock)
    for _ in range(3):
        with pytest.raises(ConnectionError):
            breaker.call(broken)
    return breaker


def test_opens_after_threshold(opened):
    assert opened.state == OPEN
    with pytest.raises(CircuitOpen):
        opened.call(lambda: "не должно выполниться")


def test_success_resets_counter(clock):
    breaker = CircuitBreaker(failure_threshold=2, clock=clock)
    for func in (broken, lambda: "ответ", broken):
        try:
            breaker.call(func)
        except ConnectionError:
            pass
    assert breaker.state == CLOSED


def test_half_open_lets_one_call_through(opened, clock):
    clock.now = 10.0
    assert opened.state == HALF_OPEN
    assert opened.allow() is True
    assert opened.allow() is False


def test_closes_after_successful_trial(opened, clock):
    clock.now = 10.0
    assert opened.call(lambda: "ответ") == "ответ"
    assert opened.state == CLOSED


def test_opens_again_after_failed_trial(opened, clock):
    clock.now = 10.0
    with pytest.raises(ConnectionError):
        opened.call(broken)
    assert opened.state == OPEN
    assert opened.retry_after == 10.0
