-- Сервис trips: схема trips и права роли trips_svc. Выполняется командой python db.py init-db от имени
-- владельца базы (роль zhurnal). Повторный запуск ничего не ломает: IF NOT EXISTS, права выдаются заново.

CREATE SCHEMA IF NOT EXISTS trips;

-- Автомобили
CREATE TABLE IF NOT EXISTS trips.cars (
    id          integer     GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    plate       text        NOT NULL UNIQUE,                  -- государственный номер
    model       text        NOT NULL DEFAULT '',              -- марка и модель
    created_at  timestamptz NOT NULL DEFAULT now()
);

-- Поездки. Столбцов frames_count и last_sign нет: число снимков и последний знак
-- знает сервис vision (GET /trips/{id}/stats).
CREATE TABLE IF NOT EXISTS trips.trips (
    id            integer     GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    car_id        integer     NOT NULL REFERENCES trips.cars (id),   -- внешний ключ внутри схемы: можно
    status        text        NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'finished')),
    started_at    timestamptz NOT NULL DEFAULT now(),
    finished_at   timestamptz,
    distance_km   numeric,
    note          text        NOT NULL DEFAULT ''
);

-- Ключи идемпотентности (повышенная сложность): повтор POST /trips с тем же ключом Idempotency-Key
-- возвращает уже созданную поездку. fingerprint – тело первого запроса: тот же ключ с другим телом – ошибка.
CREATE TABLE IF NOT EXISTS trips.idempotency_keys (
    key          text        PRIMARY KEY,
    trip_id      integer     NOT NULL REFERENCES trips.trips (id) ON DELETE CASCADE,
    fingerprint  text        NOT NULL,
    created_at   timestamptz NOT NULL DEFAULT now()
);

-- Повышенная сложность Т3.Б2.5: исходящий ящик (transactional outbox). Событие записывается сюда в той же
-- транзакции, что и завершение поездки: либо сохранено и то и другое, либо ничего. Фоновый перенос
-- (trips/outbox.py) отправляет записи с sent_at IS NULL в поток Redis и отмечает время отправки.
CREATE TABLE IF NOT EXISTS trips.outbox (
    id          bigint      GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    event_id    text        NOT NULL UNIQUE,
    stream      text        NOT NULL,                         -- events:trips
    payload     jsonb       NOT NULL,                         -- поля события
    created_at  timestamptz NOT NULL DEFAULT now(),
    sent_at     timestamptz                                   -- null – еще не отправлено
);
CREATE INDEX IF NOT EXISTS outbox_unsent ON trips.outbox (id) WHERE sent_at IS NULL;

-- Роль сервиса работает только со своей схемой: читать и менять строки, но не удалять таблицы.
GRANT USAGE ON SCHEMA trips TO trips_svc;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA trips TO trips_svc;
