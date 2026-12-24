-- Сервис notifications (Т3.Б2.5): схема notifications и права роли notifications_svc.
-- Выполняется командой python db.py init-db или сервисом migrate в compose.yaml.

CREATE SCHEMA IF NOT EXISTS notifications;

-- Роль сервиса появилась в Т3.Б2.5, а база могла быть создана раньше. В контейнере (вариант Б) zhurnal –
-- суперпользователь и создает роль сам. В варианте А роль создает повторный запуск db\db_setup.bat.
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'notifications_svc') THEN
        CREATE ROLE notifications_svc NOLOGIN;
        GRANT notifications_svc TO zhurnal;
    END IF;
END $$;

-- Уведомления о завершенных поездках. event_id – номер события trip.finished, UNIQUE: повтор того же
-- события не создает второго уведомления (INSERT ... ON CONFLICT (event_id) DO NOTHING).
CREATE TABLE IF NOT EXISTS notifications.notifications (
    id          integer     GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    event_id    text        NOT NULL UNIQUE,
    trip_id     integer     NOT NULL,
    car_plate   text        NOT NULL DEFAULT '',
    text        text        NOT NULL,                     -- «Поездка 12 завершена: 7,5 км, знаков «Стоп» 2»
    created_at  timestamptz NOT NULL DEFAULT now()
);

-- Оповещения Alertmanager (Т4.Б1.4). Отдельная таблица: прошлый выпуск о ней не знает, и откат ничего не ломает.
-- Alertmanager повторяет сообщение, пока не получит ответ 2xx: повтор отсекает UNIQUE.
CREATE TABLE IF NOT EXISTS notifications.alerts (
    id           integer     GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    fingerprint  text        NOT NULL,                    -- номер оповещения: одинаков, пока одинаковы его метки
    started_at   timestamptz NOT NULL,
    status       text        NOT NULL,                    -- firing или resolved
    text         text        NOT NULL,
    created_at   timestamptz NOT NULL DEFAULT now(),
    UNIQUE (fingerprint, started_at, status)
);

GRANT USAGE ON SCHEMA notifications TO notifications_svc;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA notifications TO notifications_svc;
