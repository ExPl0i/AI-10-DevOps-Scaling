# Образ, в котором выполняются задания конвейера (метка ubuntu-latest). Собирает setup.py:
#   docker build -t zhurnal-ci:1 infra/ci-image
# На GitHub у ubuntu-latest тот же набор: Python, Node.js для готовых действий, Git, Docker и Compose.
FROM node:24-slim AS node
FROM docker:29-cli AS docker
FROM python:3.13-slim AS python313
FROM python:3.12.16-slim

RUN apt-get update \
 && apt-get install -y --no-install-recommends git curl zstd postgresql-client \
 && rm -rf /var/lib/apt/lists/*
COPY --from=node /usr/local/bin/node /usr/local/bin/node
COPY --from=docker /usr/local/bin/docker /usr/local/bin/docker
COPY --from=docker /usr/local/libexec/docker/cli-plugins/ /usr/local/libexec/docker/cli-plugins/
# вторая версия Python для матрицы версий: рядом с основной, команда python3.13
COPY --from=python313 /usr/local/bin/python3.13 /usr/local/bin/python3.13
COPY --from=python313 /usr/local/lib/python3.13/ /usr/local/lib/python3.13/
COPY --from=python313 /usr/local/lib/libpython3.13.so.1.0 /usr/local/lib/libpython3.13.so.1.0
COPY localhost.js /opt/lab/localhost.js
# Прокси сети класса, если он есть: docker build и docker run внутри заданий получат его сами.
ARG HTTP_PROXY=
ARG HTTPS_PROXY=
ARG NO_PROXY=
RUN python -c "import json, os, pathlib; \
    found = {'httpProxy': os.getenv('HTTP_PROXY'), 'httpsProxy': os.getenv('HTTPS_PROXY'), 'noProxy': os.getenv('NO_PROXY')}; \
    folder = pathlib.Path('/root/.docker'); folder.mkdir(exist_ok=True); \
    (folder / 'config.json').write_text(json.dumps({'proxies': {'default': found}} if found['httpProxy'] else {}))"
ENV PYTHONUNBUFFERED=1 PIP_DISABLE_PIP_VERSION_CHECK=1 PIP_ROOT_USER_ACTION=ignore \
    NODE_OPTIONS="--require /opt/lab/localhost.js --no-deprecation"
