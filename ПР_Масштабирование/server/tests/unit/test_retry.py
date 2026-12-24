"""Повтор вызова: сколько попыток, какие паузы, какие исключения повторяются."""

import asyncio

import pytest

from common.retry import aretry, backoff, retry


def failing(times: int, error=ConnectionError):
    """Функция, которая первые times раз бросает исключение, а потом возвращает «готово»."""
    calls = []

    def func():
        calls.append(1)
        if len(calls) <= times:
            raise error("временный отказ")
        return "готово"

    return func, calls


def test_success_after_two_failures():
    func, calls = failing(2)
    pauses = []
    assert retry(func, attempts=3, base_delay=0.1, jitter=False, sleep=pauses.append) == "готово"
    assert len(calls) == 3
    assert pauses == [0.1, 0.2]


def test_last_failure_is_raised():
    func, calls = failing(5)
    with pytest.raises(ConnectionError):
        retry(func, attempts=3, sleep=lambda pause: None)
    assert len(calls) == 3


def test_other_errors_are_not_repeated():
    func, calls = failing(1, error=ValueError)
    with pytest.raises(ValueError):
        retry(func, attempts=3, retry_on=(ConnectionError,), sleep=lambda pause: None)
    assert len(calls) == 1


def test_backoff_grows_and_stops_at_maximum():
    assert [backoff(n, 0.5, max_delay=2.0, jitter=False) for n in range(4)] == [0.5, 1.0, 2.0, 2.0]


def test_backoff_jitter_stays_in_range():
    assert all(0.5 <= backoff(0, 1.0) <= 1.0 for _ in range(100))


def test_async_retry():
    func, calls = failing(1)

    async def call():
        return func()

    async def no_pause(pause):
        return None

    assert asyncio.run(aretry(call, attempts=2, sleep=no_pause)) == "готово"
    assert len(calls) == 2
