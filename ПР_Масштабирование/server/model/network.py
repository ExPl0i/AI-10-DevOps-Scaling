"""Готовый модуль: сеть PyTorch из итоговой работы Темы 1. Нужна для экспорта и для исполнителя torch.

Файл .pt хранит только веса. Как они соединены, знает этот код, поэтому без него и без PyTorch файл бесполезен.
"""

import pathlib

import torch
from torch import nn


def make_cnn(width: int = 32, n_classes: int = 8) -> nn.Sequential:
    """[свертка-свертка-пулинг] × 2, свертка, усреднение, полносвязный слой."""
    def block(c_in, c_out):
        return [nn.Conv2d(c_in, c_out, 3, padding=1, bias=False), nn.BatchNorm2d(c_out), nn.ReLU()]

    w = width
    return nn.Sequential(*block(3, w), *block(w, w), nn.MaxPool2d(2),
                         *block(w, 2 * w), *block(2 * w, 2 * w), nn.MaxPool2d(2),
                         *block(2 * w, 4 * w), nn.AdaptiveAvgPool2d(1), nn.Flatten(),
                         nn.Linear(4 * w, n_classes))


def load_net(weights: pathlib.Path, card: dict) -> nn.Sequential:
    """Сеть с весами из файла .pt в режиме вывода."""
    net = make_cnn(card["width"], len(card["classes"]))
    # weights_only=True: файл .pt устроен как pickle, и без этого ключа чужой файл может выполнить любой код
    net.load_state_dict(torch.load(weights, map_location="cpu", weights_only=True))
    return net.eval()
