"""З4. Автомасштабировщик: измерить, решить, применить."""

import time

import autoscaler
import pytest
from conftest import FakeStand, Load, filled, number, wait_for
from scaling import Stabilizer


def test_measure_is_load_of_one_copy():
    """Три копии по 0,5 процессора тратят 1,2 процессора: каждая занята на 80 %."""
    asked, fake = [], FakeStand(3, cpus=0.5)
    found = autoscaler.measure(fake, "vision", fake.copies("vision"), lambda query: asked.append(query) or 1.2)
    assert found == pytest.approx(0.8)
    assert len(asked) == 1
    for part in ("process_cpu_seconds_total", "rate(", "sum(", 'service="vision"', f'project="{fake.project}"'):
        assert part in asked[0], f"в запросе нет {part}: {asked[0]}"


def test_no_data():
    fake = FakeStand(4)
    assert autoscaler.measure(fake, "vision", fake.copies("vision"), lambda query: None) is None
    assert autoscaler.step(fake, "vision", Stabilizer(60), 0, lambda query: None) == (4, None, 4)
    assert fake.log == []


def test_step_adds_copies():
    fake = FakeStand(3)
    before, metric, after = autoscaler.step(fake, "vision", Stabilizer(60), 0, lambda query: 1.35)
    assert (before, after) == (3, 5)                     # загрузка 90 %, цель 60 %
    assert metric == pytest.approx(0.9)
    assert len(fake.running) == 5


def test_step_changes_nothing_at_target():
    fake = FakeStand(4)
    assert autoscaler.step(fake, "vision", Stabilizer(60), 0, lambda query: 1.2)[2] == 4
    assert fake.log == [], "число копий то же: Docker трогать незачем"


def test_step_removes_copies_later():
    fake, memory = FakeStand(5), Stabilizer(60)
    counts = [autoscaler.step(fake, "vision", memory, now, lambda query: 0.05)[2] for now in range(0, 80, 5)]
    assert counts[0] == 5
    assert counts[-1] == 3
    assert len(fake.running) == 3


def test_step_waits_for_rollout():
    """Идет поочередное обновление: лишняя копия стоит там нарочно."""
    fake = FakeStand(3)
    fake.scale("vision", 4, "новая")
    assert autoscaler.step(fake, "vision", Stabilizer(0.1), 0, lambda query: 2.0)[2] == 4
    assert len(fake.running) == 4


def test_journal():
    rows = [[number(row[1]), number(row[3])] for row in filled("Время", 4)]
    counts = [after for _, after in rows]
    assert max(counts) > 3, "в журнале нет строки, где копий стало больше трех"
    assert counts[-1] == 3, "последняя строка журнала: копий снова три"


# ================================================================ На стенде

@pytest.mark.docker
def test_copies_follow_load(stand):
    """Окно здесь 15 с вместо 60, чтобы не ждать; остальное – как в настоящем цикле."""
    if autoscaler.ask_prometheus("vector(1)") is None:
        pytest.fail("Prometheus не отвечает: python infra/setup.py --observe", pytrace=False)
    memory = Stabilizer(15)

    def turn():
        time.sleep(4)
        return autoscaler.step(stand, "vision", memory, time.monotonic())[2]
    with Load(40, (2400, 1800)) as load:
        wait_for(lambda: turn() > 3, 90, "под нагрузкой копий станет больше трех")
    wait_for(lambda: turn() == 3, 120, "без нагрузки копий снова станет три")
    assert not load.errors, f"ошибок {len(load.errors)} из {len(load.codes)}: {set(load.errors)}"
