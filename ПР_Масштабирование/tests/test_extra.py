"""Повышенная сложность: воркеры по длине очереди и откат обновления. Запуск: pytest -m extra"""

import subprocess

import autoscaler
import pytest
import rollout
from conftest import FakeStand, Load
from scaling import Stabilizer
from test_z5 import new_version

pytestmark = pytest.mark.extra


def test_worker_metric_is_queue():
    asked, fake = [], FakeStand(2, service="worker")
    found = autoscaler.measure(fake, "worker", fake.copies("worker"), lambda query: asked.append(query) or 90)
    assert found == 45, "90 задач на двух воркеров"
    assert "celery_queue_length" in asked[0]
    assert f'project="{fake.project}"' in asked[0]


def test_workers_follow_queue():
    fake, memory = FakeStand(1, service="worker"), Stabilizer(60)
    assert autoscaler.step(fake, "worker", memory, 0, lambda query: 70)[2] == 4        # 70 / 20 = 3,5
    assert autoscaler.step(fake, "worker", memory, 5, lambda query: 0)[2] == 4
    assert autoscaler.step(fake, "worker", memory, 70, lambda query: 0)[2] == 1


class SpoiledLater(FakeStand):
    """Первая копия новой версии работает, а вторая уже нет."""

    def scale(self, service, count, version=""):
        super().scale(service, count, version)
        if version == "новая" and "+5 новая" in self.log:
            self.broken = ("новая",)


def test_rollback_returns_replaced_copies(monkeypatch):
    monkeypatch.setattr(rollout.time, "sleep", lambda seconds: None)
    fake = SpoiledLater(3)
    with pytest.raises(rollout.RolloutError):
        rollout.rollout(fake, "новая", lambda text: None)
    assert [copy.version for copy in fake.copies()] == ["старая"] * 3
    assert fake.fewest == 3


@pytest.mark.docker
def test_broken_release_is_rolled_back(stand, monkeypatch):
    """В новом образе неверный путь к модели: /ready отвечает 503."""
    monkeypatch.setattr(rollout, "READY_SECONDS", 20)
    new_version("oshibka", "ENV MODEL_PATH=/models/net.onnx")
    before = {copy.name for copy in stand.copies("vision")}
    with Load(10) as load, pytest.raises(rollout.RolloutError):
        rollout.rollout(stand, "oshibka")
    assert {copy.name for copy in stand.copies("vision")} == before
    assert not load.errors
    subprocess.run(["docker", "rmi", "zhurnal_proverka/vision:oshibka", "zhurnal_proverka/model:oshibka"],
                   capture_output=True)
