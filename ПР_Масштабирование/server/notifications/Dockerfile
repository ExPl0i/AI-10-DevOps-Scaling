# Сервис уведомлений «Бортового журнала» (Т3.Б2.5). Контекст сборки – папка server (точка в конце команды):
#   docker build -f notifications/Dockerfile -t zhurnal-notifications .
#   docker run --rm --network zhurnal --name notifications --env-file .env.docker -p 127.0.0.1:8004:8000 zhurnal-notifications
FROM python:3.12.16-slim

# Адрес зеркала PyPI можно передать при сборке: --build-arg PIP_INDEX_URL=http://mirror.school.local/simple
ARG PIP_INDEX_URL=https://pypi.org/simple
ARG PIP_EXTRA_INDEX_URL=
ARG PIP_TRUSTED_HOST=
ENV PIP_INDEX_URL=${PIP_INDEX_URL} PIP_EXTRA_INDEX_URL=${PIP_EXTRA_INDEX_URL}     PIP_TRUSTED_HOST=${PIP_TRUSTED_HOST} PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1     PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1

WORKDIR /app

# Сначала только список библиотек и установка: этот слой пересобирается, лишь когда меняется requirements.txt
COPY notifications/requirements.txt notifications/requirements.txt
RUN pip install -r notifications/requirements.txt

# Обычный пользователь без прав администратора (uid 10001): создается до кода, чтобы слой тоже кэшировался
RUN useradd --create-home --uid 10001 app

# Код меняется чаще всего, поэтому копируется последним
COPY config.py db.py ./
COPY common/ common/
COPY notifications/ notifications/

# Т4.Б1.2: из какого коммита собран образ. Стоит после установки библиотек: номер новый в каждой сборке,
# и все слои ниже него собираются заново.
ARG VERSION=dev
ENV VERSION=${VERSION}

USER app
EXPOSE 8000
# --host 0.0.0.0: слушать все адреса контейнера, иначе запросы снаружи контейнера не дойдут
# --reset-contextvars (Т4.Б1.5): каждый запрос начинается с пустым контекстом. Без ключа второй запрос того же
# соединения иногда получал контекст первого, и его участки попадали в чужую трассу
CMD ["uvicorn", "notifications.app:app", "--host", "0.0.0.0", "--port", "8000", "--reset-contextvars"]
