"""З5. Поочередное обновление без единой ошибки."""

import subprocess

import pytest
import rollout
from conftest import PROJECT, FakeStand, Load, health


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    """В тестах с подставным стендом ждать по-настоящему незачем."""
    monkeypatch.setattr(rollout, "READY_SECONDS", 5)
    monkeypatch.setattr(rollout.time, "sleep", lambda seconds: None)


def test_wait_ready():
    fake = FakeStand(3)
    fake.scale("vision", 4)
    assert rollout.wait_ready(fake, "vision-4", 5) is True
    assert fake.copies()[-1].health == "healthy"


def test_wait_ready_gives_up():
    assert rollout.wait_ready(FakeStand(3, ready_after=10**9), "vision-1", 1) is True
    slow = FakeStand(3, ready_after=10**9)
    slow.scale("vision", 4)
    assert rollout.wait_ready(slow, "vision-4", 0.3) is False, "время вышло, а копия все еще starting"
    broken = FakeStand(3, broken=("новая",))
    broken.scale("vision", 4, "новая")
    assert rollout.wait_ready(broken, "vision-4", 5) is False, "unhealthy – не готова"


def test_order():
    fake = FakeStand(3)
    assert rollout.rollout(fake, "новая", lambda text: None) == 3
    assert fake.log == ["+4 новая", "-1", "+5 новая", "-2", "+6 новая", "-3"], "сначала новая копия, потом минус старая"
    assert {copy.version for copy in fake.copies()} == {"новая"}


def test_never_fewer_ready_copies():
    fake = FakeStand(3)
    rollout.rollout(fake, "новая", lambda text: None)
    assert fake.fewest == 3, f"был момент, когда готовых копий осталось {fake.fewest}"


def test_nothing_to_do():
    fake = FakeStand(3, version="новая")
    assert rollout.rollout(fake, "новая", lambda text: None) == 0
    assert fake.log == []


def test_broken_version_stops():
    fake = FakeStand(3, broken=("новая",))
    with pytest.raises(rollout.RolloutError):
        rollout.rollout(fake, "новая", lambda text: None)
    assert [copy.version for copy in fake.copies()] == ["старая"] * 3, "старые копии работают, негодной новой нет"


# ================================================================ На стенде

def new_version(name: str, extra: str = "") -> None:
    """Образы новой версии: те же проверочные, но с другим номером."""
    for image in ("vision", "model"):
        text = f"FROM {PROJECT}/{image}:proverka\nENV VERSION={name}\n{extra}\n"
        subprocess.run(["docker", "build", "-q", "-t", f"{PROJECT}/{image}:{name}", "-"], input=text.encode(),
                       capture_output=True, check=True)


@pytest.mark.docker
def test_rollout_without_errors(stand, monkeypatch):
    monkeypatch.undo()                                   # здесь время настоящее
    new_version("vypusk")
    count = len(stand.copies("vision"))
    with Load(20) as load:
        rollout.rollout(stand, "vypusk")
    copies = stand.copies("vision")
    assert [copy.version for copy in copies] == ["vypusk"] * count
    assert health()["versions"]["vision"] == "vypusk"
    assert not load.errors, f"ошибок {len(load.errors)} из {len(load.codes)}, коды {set(load.errors)}"
