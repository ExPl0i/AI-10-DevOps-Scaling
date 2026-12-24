-- Сервис vision: схема vision и права роли vision_svc. Выполняется командой python db.py init-db.

CREATE SCHEMA IF NOT EXISTS vision;

-- Снимки с камеры автомобиля. trip_id – обычное число, а не внешний ключ: таблица поездок
-- в другой схеме, и за то, что поездка существует, отвечает код (vision спрашивает сервис trips: GET /trips/{id}).
CREATE TABLE IF NOT EXISTS vision.frames (
    id        integer     GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    trip_id   integer     NOT NULL,
    taken_at  timestamptz NOT NULL DEFAULT now(),
    image     bytea       NOT NULL                            -- файл PNG целиком
);
CREATE INDEX IF NOT EXISTS frames_trip_id ON vision.frames (trip_id);

-- Пакеты снимков (Т3.Б2.3): архив с карты памяти камеры, который распознают воркеры в фоне.
-- Пакет снимков (Т3.Б2.3); ход пакета, пока он идет, – в хранилище результатов Celery (Т3.Б2.4).
CREATE TABLE IF NOT EXISTS vision.batches (
    id          integer     GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    trip_id     integer     NOT NULL,
    total       integer     NOT NULL,                          -- сколько снимков в пакете
    created_at  timestamptz NOT NULL DEFAULT now()
);
-- Т3.Б2.4: номер группы задач Celery (по ней считается ход пакета) и итог, который записывает итоговая задача.
ALTER TABLE vision.batches ADD COLUMN IF NOT EXISTS group_id    text;
ALTER TABLE vision.batches ADD COLUMN IF NOT EXISTS done        integer;
ALTER TABLE vision.batches ADD COLUMN IF NOT EXISTS failed      integer;
ALTER TABLE vision.batches ADD COLUMN IF NOT EXISTS finished_at timestamptz;
-- Снимок из пакета знает свой пакет; у снимков, присланных по одному, batch_id пустой.
-- ADD COLUMN IF NOT EXISTS: столбец добавляется и в базу, где таблица frames уже есть (том pgdata).
ALTER TABLE vision.frames ADD COLUMN IF NOT EXISTS batch_id integer REFERENCES vision.batches (id);

-- Результаты распознавания: один на снимок (UNIQUE: на нем держится идемпотентность воркера, Т3.Б2.3, З6).
-- Пока воркер не распознал снимок пакета, строки здесь нет. Внешний ключ внутри схемы остается.
CREATE TABLE IF NOT EXISTS vision.detections (
    id             integer     GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    frame_id       integer     NOT NULL UNIQUE REFERENCES vision.frames (id) ON DELETE CASCADE,
    label          integer     NOT NULL,                      -- номер класса знака
    label_name     text        NOT NULL,                      -- название знака
    confidence     real        NOT NULL,                      -- вероятность ответа модели
    model_version  text        NOT NULL,
    created_at     timestamptz NOT NULL DEFAULT now()
);

GRANT USAGE ON SCHEMA vision TO vision_svc;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA vision TO vision_svc;
