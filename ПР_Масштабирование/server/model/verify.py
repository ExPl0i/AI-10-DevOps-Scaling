"""Сверка файлов ONNX с эталонными ответами: тот ли это ответ, что был у PyTorch.

    python -m model.verify            все файлы model/release; код завершения 1 – выпускать нельзя

Эталоны – model/reference.json: 10 снимков и вероятности всех классов, посчитанные сразу после обучения.
"""

import json
import pathlib
import sys

import numpy as np
import onnxruntime

from model.prepare import prepare, softmax

FOLDER = pathlib.Path(__file__).resolve().parent
TOLERANCE = 0.002                                          # насколько вероятность может отличаться от эталона


# ================================================================ З2. Сверка

def compare(model_file: pathlib.Path, card: dict, folder: pathlib.Path = FOLDER) -> list[dict]:
    """Ответы модели на эталонных снимках:
        [{"file": "ref_01.png", "expected": "Стоп", "found": "Стоп", "difference": 0.0001}, …]
    difference – самое большое расхождение среди вероятностей всех классов этого снимка."""
    reference = json.loads((folder / "reference.json").read_text(encoding="utf-8"))
    session = onnxruntime.InferenceSession(str(model_file), providers=["CPUExecutionProvider"])
    rows = []
    for example in reference["examples"]:
        if card["version"] not in example["expected"]:
            raise ValueError(f"в reference.json нет эталона для версии {card['version']}")
        expected = example["expected"][card["version"]]
        image = (folder / "reference" / example["file"]).read_bytes()
        found = softmax(session.run(["logits"], {"images": prepare(image, card)})[0])[0]
        right = np.array([expected["probabilities"][name] for name in card["classes"]])
        rows.append({"file": example["file"], "expected": expected["label_name"],
                     "found": card["classes"][int(found.argmax())],
                     "difference": float(np.abs(found - right).max())})
    return rows


# ================================================================ Готовая часть

def problems(rows: list[dict]) -> list[str]:
    """Чем ответы отличаются от эталонов. Пустой список – модель можно выпускать."""
    found = [f"{row['file']}: ответ «{row['found']}», а в эталоне «{row['expected']}»"
             for row in rows if row["found"] != row["expected"]]
    return found + [f"{row['file']}: расхождение {row['difference']:.4f} больше допуска {TOLERANCE}"
                    for row in rows if row["difference"] > TOLERANCE]


def main(release: pathlib.Path = FOLDER / "release") -> int:
    files, bad = sorted(release.glob("*.onnx")), False
    if not files:
        print(f"в папке {release} нет файлов .onnx: сначала python -m model.export")
        return 1
    for path in files:
        card = json.loads(path.with_suffix(".json").read_text(encoding="utf-8"))
        rows = compare(path, card)
        wrong = problems(rows)
        bad = bad or bool(wrong) or not rows
        largest = max((row["difference"] for row in rows), default=0)
        print(f"{path.name}, версия {card['version']}: снимков {len(rows)}, наибольшее расхождение {largest:.6f}, "
              + ("ВЫПУСКАТЬ НЕЛЬЗЯ" if wrong else "совпадает с эталоном"))
        for line in wrong:
            print("  " + line)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
