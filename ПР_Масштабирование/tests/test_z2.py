"""З2. Сторож перезапускает зависшие копии."""

import subprocess
import time

import pytest
import watchdog
from conftest import FakeStand, Load, wait_for


@pytest.fixture
def fake():
    return FakeStand(3)


def test_healthy_are_left_alone(fake):
    assert watchdog.choose(fake.copies(), {}, now=100) is None
    assert watchdog.watch(fake, {}) is None
    assert fake.log == []


def test_unhealthy_is_chosen(fake):
    fake.spoil(2)
    assert watchdog.choose(fake.copies(), {}, now=100).number == 2


def test_starting_is_not_unhealthy(fake):
    """Копия загружает модель: перезапуск начал бы загрузку сначала."""
    fake.scale("vision", 4)
    assert watchdog.choose(fake.copies(), {}, now=100) is None


def test_one_at_a_time(fake):
    for number in (1, 2, 3):
        fake.spoil(number)
    restarted = {}
    watchdog.watch(fake, restarted)
    assert len(fake.log) == 1, "за один проход перезапускается одна копия"
    watchdog.watch(fake, restarted)
    assert fake.log == ["restart 1", "restart 2"], "следующий проход берет следующую копию"


def test_copy_has_time_to_start(fake):
    fake.spoil(2)
    name = fake.copies()[1].name
    assert watchdog.choose(fake.copies(), {name: 100}, now=130) is None, "прошло 30 с из 60: рано"
    assert watchdog.choose(fake.copies(), {name: 100}, now=161).number == 2


# ================================================================ На стенде

HANG = ("import urllib.request as r\ntry: r.urlopen(r.Request('http://127.0.0.1:8000/debug/hang', method='POST'), "
        "timeout=1)\nexcept OSError: pass")


@pytest.mark.docker
def test_hung_copy_is_restarted(stand):
    """Копия зависает под нагрузкой. Сторож снимает зависание за 30 секунд, и ни один запрос не теряется."""
    name, restarted = stand.copies("vision")[1].name, {}
    with Load(10) as load:
        time.sleep(2)
        subprocess.run(["docker", "exec", name, "python", "-c", HANG], check=True)
        spent = wait_for(lambda: watchdog.watch(stand, restarted), 45, "сторож перезапустит зависшую копию")
        wait_for(lambda: all(copy.health == "healthy" for copy in stand.copies("vision")), 60, "копия снова готова")
    assert list(restarted) == [name]
    assert spent <= 30, f"копия висела {spent:.0f} с"
    assert not load.errors, f"потеряно запросов: {len(load.errors)} из {len(load.codes)}, коды {set(load.errors)}"
