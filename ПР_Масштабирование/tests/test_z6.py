"""З6. Чем Kubernetes заменяет ваши скрипты."""

import pytest
from conftest import filled

SCALER = ("hpa", "horizontalpodautoscaler", "масштабировщик")
OBJECTS = {"watchdog": ("проба", "живости", "liveness"), "scaling": SCALER, "autoscaler": SCALER,
           "rollout": ("deployment", "развертывание"), "replicas": ("service", "служба")}


@pytest.mark.parametrize("script", OBJECTS)
def test_table(script):
    rows = {row[0].split(".")[0].split("/")[-1]: row[1].lower() for row in filled("Что написано нами", 2)}
    assert script in rows, f"в таблице нет строки {script}.py"
    assert any(word in rows[script] for word in OBJECTS[script]), f"{script}.py: в Kubernetes это другой объект"
