# Сервис распознавания «Бортового журнала» и воркер Celery. Многоэтапная сборка, файл модели на томе.
# С Т4.Б2.1 PyTorch в образе нет: сеть считает ONNX Runtime. Контекст сборки – папка server:
#   docker build -f vision/Dockerfile -t zhurnal-vision .

# ---------- Этап 1: сборка. Здесь все, что нужно только для установки библиотек ----------
FROM python:3.12.16-slim AS build

# Адрес зеркала PyPI можно передать при сборке: --build-arg PIP_INDEX_URL=http://mirror.school.local/simple
ARG PIP_INDEX_URL=https://pypi.org/simple
ARG PIP_TRUSTED_HOST=
ENV PIP_INDEX_URL=${PIP_INDEX_URL} PIP_TRUSTED_HOST=${PIP_TRUSTED_HOST} \
    PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1

# Библиотеки ставятся в виртуальное окружение /opt/venv: итоговый этап заберет его одной папкой
RUN python -m venv /opt/venv
ENV PATH=/opt/venv/bin:$PATH
COPY vision/requirements.txt vision/requirements-observe.txt /tmp/
RUN pip install -r /tmp/requirements.txt -r /tmp/requirements-observe.txt

# ---------- Этап 2: итоговый образ. Только Python, готовое окружение и код ----------
FROM python:3.12.16-slim

# исполнитель и файл модели – свойство образа: библиотека здесь есть только для одного из них
ENV PATH=/opt/venv/bin:$PATH PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    MODEL_BACKEND=onnx MODEL_PATH=/models/sign_cnn.onnx

# Обычный пользователь без прав администратора (uid 10001), как у остальных сервисов
RUN useradd --create-home --uid 10001 app
COPY --from=build /opt/venv /opt/venv

WORKDIR /app
COPY config.py db.py ./
COPY common/ common/
COPY model/prepare.py model/
COPY vision/ vision/

# Файла модели в образе нет: его кладет на том /models образ model.
# Т4.Б1.2: из какого коммита собран образ. Стоит после установки библиотек: номер новый в каждой сборке,
# и все слои ниже него собираются заново.
ARG VERSION=dev
ENV VERSION=${VERSION}

USER app
EXPOSE 8000

# «Готов» – модель загружена. Пока идет start-period, неудачные проверки не считаются: модель может грузиться долго.
# В образе slim нет curl, поэтому адрес /ready опрашивает сам Python.
HEALTHCHECK --interval=10s --timeout=3s --start-period=60s --start-interval=1s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/ready', timeout=2)"]

# --reset-contextvars (Т4.Б1.5): каждый запрос начинается с пустым контекстом. Без ключа второй запрос того же
# соединения иногда получал контекст первого, и его участки попадали в чужую трассу
CMD ["uvicorn", "vision.app:app", "--host", "0.0.0.0", "--port", "8000", "--reset-contextvars"]
