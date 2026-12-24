"""З3. Сколько копий нужно: формула Kubernetes, допуск, пределы, окно стабилизации."""

import pytest
from conftest import filled, number
from scaling import Stabilizer, decide


@pytest.mark.parametrize("current, metric, right", [
    (3, 0.90, 5),                                        # 3 · 0,9 / 0,6 = 4,5 – вверх до 5
    (5, 0.90, 8),                                        # 7,5
    (6, 0.30, 3),                                        # ровно 3
    (6, 0.31, 4),                                        # 3,1 – тоже вверх: недобор хуже перебора
    (4, 0.00, 1),                                        # нагрузки нет – меньше минимума не бывает
])
def test_formula(current, metric, right):
    assert decide(current, metric, 0.6, minimum=1, maximum=20) == right


@pytest.mark.parametrize("metric", [0.545, 0.60, 0.655])
def test_tolerance(metric):
    assert decide(4, metric, 0.6, 1, 20) == 4, "до 10 % от цели – ничего не менять"


def test_limits():
    assert decide(5, 1.0, 0.6, 3, 6) == 6
    assert decide(4, 0.01, 0.6, 3, 6) == 3
    assert decide(2, 0.6, 0.6, 3, 6) == 3, "метрика у цели, но копий меньше минимума"


def test_no_data():
    assert decide(5, None, 0.6, 3, 6) == 5, "нет данных – не повод убирать копии"


def test_growth_is_immediate():
    memory = Stabilizer(60)
    assert memory.choose(0, 3, 3) == 3
    assert memory.choose(5, 3, 5) == 5


def test_reduction_waits():
    memory = Stabilizer(60)
    memory.choose(0, 5, 5)
    assert [memory.choose(now, 5, 3) for now in (5, 30, 59)] == [5, 5, 5]
    assert memory.choose(61, 5, 3) == 3, "за последние 60 с больше трех копий ни разу не понадобилось"


def test_reduction_is_gradual():
    """Убирать нужно до наибольшего числа из окна, а не сразу до последнего решения."""
    memory = Stabilizer(60)
    memory.choose(0, 6, 6)
    memory.choose(20, 6, 4)
    memory.choose(40, 6, 3)
    assert memory.choose(65, 6, 3) == 4
    assert memory.choose(85, 4, 3) == 3


def test_oscillation():
    """Метрика прыгает вокруг цели: без окна копии добавлялись бы и убирались каждые 5 секунд."""
    memory, copies, seen = Stabilizer(60), 4, []
    for turn in range(40):
        copies = memory.choose(turn * 5, copies, decide(copies, 0.75 if turn % 2 else 0.35, 0.6, 3, 5))
        seen.append(copies)
    assert set(seen[1:]) == {5}, f"число копий прыгает: {seen}"


def test_restart_does_not_drop_copies():
    """Автомасштабировщик только что запустили, прошлого он не знает."""
    memory = Stabilizer(60)
    assert memory.choose(1000, 6, 3) == 6


def test_table():
    rows = filled("Копий сейчас", 4)
    assert len(rows) >= 5, "в таблице З3 пять строк"
    for current, metric, target, answer in (row[:4] for row in rows):
        now, load, goal = number(current), number(metric.rstrip(" %")), number(target.rstrip(" %"))
        assert number(answer) == decide(int(now), load, goal, 1, 100), f"строка {current} | {metric} | {target}"
