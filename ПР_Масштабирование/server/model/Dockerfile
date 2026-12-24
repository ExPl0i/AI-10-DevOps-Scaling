# Модель как часть выпуска: файлы ONNX и паспорта в маленьком образе. Контекст сборки – папка server:
#   docker build -f model/Dockerfile -t zhurnal-model .
#   docker build -f model/Dockerfile --target files --output release .     только файлы, без образа
# Контейнер один раз копирует файлы на том, с которого их читают vision и worker, и завершается.
# Поэтому откат возвращает не только прежний код, но и прежнюю модель.

# ---------- Этап 1: мастерская. PyTorch нужен только здесь ----------
FROM python:3.12.16-slim AS export
ARG PIP_INDEX_URL=https://pypi.org/simple
ARG PIP_TRUSTED_HOST=
ENV PIP_INDEX_URL=${PIP_INDEX_URL} PIP_TRUSTED_HOST=${PIP_TRUSTED_HOST} \
    PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1 PIP_ROOT_USER_ACTION=ignore PYTHONDONTWRITEBYTECODE=1
COPY model/requirements.txt /tmp/requirements.txt
RUN pip install -r /tmp/requirements.txt
WORKDIR /app
COPY model/ model/
RUN python -m model.export
RUN python -m model.verify                   # расхождение больше допуска – код 1, и образ не соберется

# ---------- Этап 2: только файлы выпуска ----------
FROM scratch AS files
COPY --from=export /app/model/release/ /

# ---------- Этап 3: образ, который кладет файлы на том ----------
FROM python:3.12.16-slim
COPY --from=files / /model/
CMD ["cp", "-r", "/model/.", "/models/"]
