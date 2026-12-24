"""Экспорт модели в ONNX: из весов и паспорта получаются файлы выпуска.

    python -m model.export            model/*.pt -> model/release/*.onnx и model/release/*.json

Запускается из папки server. То же самое делает сборка образа model (model/Dockerfile).
"""

import hashlib
import json
import logging
import pathlib
import shutil
import sys

import onnx
import torch

from model.network import load_net

FOLDER = pathlib.Path(__file__).resolve().parent
RELEASE = FOLDER / "release"
OPSET = 20                                                 # версия набора операций ONNX
logging.getLogger("torch.onnx").setLevel(logging.ERROR)    # не сообщать, что torchvision не установлен


# ================================================================ З1. Экспорт

def export_model(net: torch.nn.Module, size: int, target: pathlib.Path) -> None:
    """Сохраняет сеть в файл ONNX target. Вход images: (сколько угодно снимков, 3, size, size), выход logits."""
    example = torch.zeros(2, 3, size, size)                # по этому примеру PyTorch проходит всю сеть
    torch.onnx.export(
        net, (example,), str(target),
        input_names=["images"], output_names=["logits"],
        dynamic_shapes=({0: torch.export.Dim("batch")},),  # первая размерность любая, а не 2, как у примера
        opset_version=OPSET,
        external_data=False,                               # веса внутри файла, а не рядом в .onnx.data
        verbose=False,
    )
    tidy(target)
    onnx.checker.check_model(str(target))


def tidy(target: pathlib.Path) -> None:
    """Готовая функция. PyTorch записывает в файл пути к исходному коду на этом компьютере, а поля операций
    расставляет в случайном порядке. Модели все равно, но сумма файла получалась бы на каждом компьютере своя."""
    found = onnx.load(target)
    graph = found.graph
    for part in (found, graph, *graph.node, *graph.input, *graph.output, *graph.value_info, *graph.initializer):
        part.ClearField("metadata_props")
        part.ClearField("doc_string")
    for node in graph.node:
        node.attribute.sort(key=lambda one: one.name)
    onnx.save(found, target)


# ================================================================ З4. Паспорт

def file_sum(path: pathlib.Path) -> str:
    """SHA-256 файла: 64 шестнадцатеричных знака."""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def make_passport(card: dict, weights: pathlib.Path, target: pathlib.Path) -> dict:
    """Паспорт выпуска: все поля исходного паспорта card и сведения о файле ONNX."""
    size = card["input_size"]
    return {
        **card,
        "format": "onnx",
        "opset": OPSET,
        "file": target.name,
        "sha256": file_sum(target),
        "source": {"file": weights.name, "sha256": file_sum(weights)},
        "input": {"name": "images", "type": "float32", "shape": ["batch", 3, size, size]},
        "output": {"name": "logits", "type": "float32", "shape": ["batch", len(card["classes"])]},
    }


# ================================================================ Готовая часть

def export_all(folder: pathlib.Path = FOLDER, release: pathlib.Path = RELEASE) -> list[pathlib.Path]:
    """Все веса папки folder -> файлы ONNX и паспорта в папке release. Старое содержимое release удаляется."""
    shutil.rmtree(release, ignore_errors=True)
    release.mkdir(parents=True)
    made = []
    for weights in sorted(folder.glob("*.pt")):
        card = json.loads(weights.with_suffix(".json").read_text(encoding="utf-8"))
        target = release / f"{weights.stem}.onnx"
        export_model(load_net(weights, card), card["input_size"], target)
        passport = make_passport(card, weights, target)
        target.with_suffix(".json").write_text(json.dumps(passport, ensure_ascii=False, indent=2) + "\n",
                                               encoding="utf-8", newline="\n")
        made.append(target)
    return made


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    for path in export_all():
        print(f"{path.name}: {path.stat().st_size / 1000:.0f} КБ, SHA-256 {file_sum(path)[:12]}…")
