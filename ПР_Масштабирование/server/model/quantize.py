"""Повышенная сложность: веса в 8 битах вместо 32 и цена этого.

    python -m model.quantize          сравнение двух файлов на 500 снимках data/batch_500.zip

Файл попадает в model/quantized, а не в model/release: в выпуск он сам не пойдет.
"""

import contextlib
import csv
import io
import json
import logging
import pathlib
import statistics
import sys
import time
import zipfile

import numpy as np
import onnxruntime
from onnxruntime.quantization import QuantType, quantize_dynamic

from model.prepare import prepare, softmax

FOLDER = pathlib.Path(__file__).resolve().parent
SOURCE = FOLDER / "release" / "sign_cnn.onnx"
TARGET = FOLDER / "quantized" / "sign_cnn_int8.onnx"
PHOTOS = FOLDER.parent / "data" / "batch_500.zip"
logging.getLogger().setLevel(logging.ERROR)                # без совета сначала упростить граф: он уже простой


def quantize(source: pathlib.Path, target: pathlib.Path) -> None:
    """Динамическая квантизация: веса хранятся в 8 битах без знака, масштаб входа считается при каждом вызове."""
    target = target.resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    with contextlib.chdir(source.parent):                  # только имя файла: русские буквы в пути библиотека не читает
        quantize_dynamic(source.name, target, weight_type=QuantType.QUInt8)


def score(right: np.ndarray, found: np.ndarray, usual: np.ndarray) -> dict:
    """Что изменилось. right – верные номера классов, found и usual – вероятности (снимки, классы)
    маленькой и обычной модели. Возвращает {"correct": верных ответов маленькой модели,
    "changed": у скольких снимков ответ стал другим, "difference": наибольшее расхождение вероятности}."""
    return {"correct": int((found.argmax(axis=1) == right).sum()),
            "changed": int((found.argmax(axis=1) != usual.argmax(axis=1)).sum()),
            "difference": float(np.abs(found - usual).max())}


# ================================================================ Готовая часть

def read_photos(card: dict) -> tuple[np.ndarray, np.ndarray]:
    """Вход модели (500, 3, 32, 32) и верные номера классов."""
    with zipfile.ZipFile(PHOTOS) as archive:
        rows = list(csv.DictReader(io.StringIO(archive.read("batch_500.csv").decode("utf-8"))))
        images = np.concatenate([prepare(archive.read(row["file"]), card) for row in rows])
    return images, np.array([int(row["true_label"]) for row in rows])


def run(path: pathlib.Path, images: np.ndarray) -> tuple[np.ndarray, float]:
    """Вероятности всех снимков и медиана времени одного снимка в один поток, мс."""
    options = onnxruntime.SessionOptions()
    options.intra_op_num_threads = 1
    session = onnxruntime.InferenceSession(str(path), options, providers=["CPUExecutionProvider"])
    times = []
    for number in range(300):
        started = time.perf_counter()
        session.run(None, {"images": images[number:number + 1]})
        times.append(time.perf_counter() - started)
    return softmax(session.run(None, {"images": images})[0]), statistics.median(times) * 1000


def main() -> None:
    if not SOURCE.is_file():
        sys.exit("нет файла model/release/sign_cnn.onnx: сначала python -m model.export")
    card = json.loads(SOURCE.with_suffix(".json").read_text(encoding="utf-8"))
    quantize(SOURCE, TARGET)
    images, right = read_photos(card)
    usual, usual_ms = run(SOURCE, images)
    small, small_ms = run(TARGET, images)
    print(f"{'файл':<20}{'КБ':>6}{'мс на снимок':>15}{'верно из 500':>15}")
    for path, chances, ms in ((SOURCE, usual, usual_ms), (TARGET, small, small_ms)):
        correct = score(right, chances, usual)["correct"]
        print(f"{path.name:<20}{path.stat().st_size / 1000:>6.0f}{ms:>15.2f}{correct:>15}".replace(".", ",")
              .replace(",onnx", ".onnx"))
    found = score(right, small, usual)
    print(f"другой ответ у {found['changed']} снимков, наибольшее расхождение вероятности "
          f"{found['difference']:.3f}".replace(".", ","))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
