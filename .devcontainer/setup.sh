#!/usr/bin/env bash
# Подготовка машины GitHub Codespaces для занятия «Т4.Б2.3 Масштабирование».
# Запускается один раз при создании машины (postCreateCommand в devcontainer.json).
set -euo pipefail
cd "$(dirname "$0")/.."
PROJECT="ПР_Масштабирование"

echo "Установка библиотек из $PROJECT/requirements.txt..."
python -m pip install --upgrade pip
python -m pip install -r "$PROJECT/requirements.txt" ipykernel

echo
echo "Готово. Перейдите в папку работы: cd \"$PROJECT\", затем поднимите стенд: python infra/setup.py"
