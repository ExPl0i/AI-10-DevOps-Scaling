"""З1. Шлюз узнает копии заново, отдает запросы готовым и обходит те, что не отвечают."""

import asyncio
import subprocess
import time

import pytest
from common.breaker import OPEN
from common.replicas import Replicas
from conftest import Car, Load, camera_frame, container_id, wait_for

A, B, C = "http://a:8000", "http://b:8000", "http://c:8000"


class Net:
    """Сеть понарошку: какие копии видит DNS и какие из них готовы."""

    def __init__(self, *urls):
        self.now, self.urls, self.not_ready, self.asked = 0.0, set(urls), set(), []

    async def lookup(self, base_url):
        return set(self.urls)

    async def ready(self, url):
        self.asked.append(url)
        await asyncio.sleep(0.1)
        return url not in self.not_ready


@pytest.fixture
def net():
    return Net(A, B, C)


@pytest.fixture
def replicas(net):
    found = Replicas("http://vision:8000", lookup=net.lookup, ready=net.ready, clock=lambda: net.now)
    asyncio.run(found.refresh())
    return found


def picked(replicas, times=6, **skip):
    return [replica.url if replica else None for replica in (replicas.pick(**skip) for _ in range(times))]


def test_round_robin(replicas):
    found = picked(replicas)
    assert sorted(found[:3]) == [A, B, C], "три запроса подряд – три разные копии"
    assert found[:3] == found[3:], "четвертый запрос снова идет в первую копию"


def test_new_copy_is_found(net, replicas):
    net.urls.add("http://d:8000")
    asyncio.run(replicas.refresh())
    assert "http://d:8000" in picked(replicas, 8), "после refresh новая копия должна получать запросы"


def test_gone_copy_is_forgotten(net, replicas):
    net.urls.remove(B)
    asyncio.run(replicas.refresh())
    assert B not in picked(replicas, 8)
    assert set(replicas.known) == {A, C}


def test_not_ready_copy_waits(net, replicas):
    """Контейнер запущен, а модель еще загружается: в DNS копия есть, запросов ей не отдаем."""
    net.urls.add("http://d:8000")
    net.not_ready.add("http://d:8000")
    asyncio.run(replicas.refresh())
    assert "http://d:8000" not in picked(replicas, 8)
    net.not_ready.clear()
    asyncio.run(replicas.refresh())
    assert "http://d:8000" in picked(replicas, 8)


def test_all_are_asked_at_once(net, replicas):
    net.urls |= {f"http://copy{number}:8000" for number in range(10)}
    began = time.perf_counter()
    asyncio.run(replicas.refresh())
    assert time.perf_counter() - began < 0.6, "13 ответов по 0,1 с должны прийти одновременно: asyncio.gather"


def test_open_breaker_is_skipped(net, replicas):
    for _ in range(3):
        replicas.known[B].breaker.record_failure()
    assert replicas.known[B].breaker.state == OPEN
    assert B not in picked(replicas, 8)
    net.now = 10.5                                       # прошло 10 секунд: одна пробная попытка
    assert picked(replicas, 8).count(B) == 1


def test_breaker_survives_refresh(replicas):
    for _ in range(3):
        replicas.known[B].breaker.record_failure()
    asyncio.run(replicas.refresh())
    assert B not in picked(replicas, 8), "предохранитель знакомой копии после refresh должен остаться прежним"


def test_skip(replicas):
    assert set(picked(replicas, 6, skip={A, B})) == {C}
    assert replicas.pick(skip={A, B, C}) is None


def test_nobody_is_ready(net, replicas):
    """Все копии перегружены и не успевают ответить на /ready. Отказать всем подряд хуже, чем попробовать."""
    net.not_ready = {A, B, C}
    asyncio.run(replicas.refresh())
    assert None not in picked(replicas)


# ================================================================ На стенде

@pytest.mark.docker
def test_five_copies_answer(stand):
    stand.scale("vision", 5)
    names = {container_id(copy.name) for copy in stand.copies("vision")}
    car, frame, seen = Car(), camera_frame((64, 64)), set()

    def all_answered():
        seen.update(car.send(frame)[1] for _ in range(10))
        return names <= seen
    wait_for(all_answered, 30, f"ответы от пяти копий, пока ответили {len(names & seen)}")


@pytest.mark.docker
def test_stopped_copy_gets_nothing(stand):
    stand.scale("vision", 4)
    wait_for(lambda: all(copy.health == "healthy" for copy in stand.copies("vision")), 60, "четыре готовые копии")
    name = stand.copies("vision")[0].name
    victim = container_id(name)
    with Load(10) as load:
        time.sleep(3)
        subprocess.run(["docker", "stop", "-t", "5", name], capture_output=True, check=True)
        already = len(load.instances)
        time.sleep(4)
    subprocess.run(["docker", "start", name], capture_output=True, check=True)
    assert not load.errors, f"пока копия останавливалась, шлюз ответил {load.errors}"
    assert victim not in load.instances[already:], "остановленная копия не может отвечать"
    stand.scale("vision", 3)
