"""Готовый модуль: что происходит со снимком до модели и с ее числами после. PyTorch здесь не нужен.

Подготовка – часть модели: сеть обучена на снимках 32 × 32 с этой нормализацией и на других числах отвечает
неверно. Поэтому один и тот же код вызывают и сервис vision, и сверка с эталонами.
"""

import io

import numpy as np
from PIL import Image, UnidentifiedImageError


def decode_image(data: bytes) -> np.ndarray:
    """Байты PNG или JPEG -> массив uint8 32 × 32 × 3."""
    try:
        image = Image.open(io.BytesIO(data))
        image.load()
    except (UnidentifiedImageError, OSError):
        raise ValueError("не удалось прочитать изображение: нужен файл PNG или JPEG") from None
    image = image.convert("RGB")
    if image.size != (32, 32):
        image = image.resize((32, 32), Image.Resampling.BILINEAR)
    return np.asarray(image, dtype=np.uint8)


def prepare(data: bytes, card: dict) -> np.ndarray:
    """Байты снимка -> вход модели: float32, форма (1, 3, 32, 32). Среднее и разброс берутся из паспорта."""
    mean, std = (np.array(card["norm"][key], dtype=np.float32) for key in ("mean", "std"))
    pixels = decode_image(data).astype(np.float32) / 255
    return ((pixels - mean) / std).transpose(2, 0, 1)[None]


def softmax(logits: np.ndarray) -> np.ndarray:
    """Выход модели -> вероятности, сумма каждой строки равна 1."""
    powers = np.exp(logits - logits.max(axis=1, keepdims=True))
    return powers / powers.sum(axis=1, keepdims=True)
