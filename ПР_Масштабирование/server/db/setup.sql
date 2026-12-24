-- «Бортовой журнал». Роли и базы данных (вариант А: архив PostgreSQL без установки).
-- Выполняется один раз от имени суперпользователя postgres; пароль передается переменной psql:
--     psql -U postgres -v password=ваш_пароль -f db/setup.sql
-- Тот же пароль записывается в файл .env. Скрипт можно запускать повторно: то, что уже есть, не создается.

\set ON_ERROR_STOP on

-- Роль (пользователь) zhurnal: от ее имени подключается приложение.
SELECT format('CREATE ROLE zhurnal LOGIN PASSWORD %L', :'password')
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'zhurnal')
\gexec

-- Рабочая база и база для тестов; владелец обеих – zhurnal.
SELECT 'CREATE DATABASE zhurnal OWNER zhurnal'
WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = 'zhurnal')
\gexec

SELECT 'CREATE DATABASE zhurnal_test OWNER zhurnal'
WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = 'zhurnal_test')
\gexec

-- Роли модулей trips, vision, reports, notifications (задание З5 занятия Т3.Б1.1). Без входа по паролю: приложение
-- подключается как zhurnal и переключается на роль модуля командой SET ROLE.
SELECT format('CREATE ROLE %I NOLOGIN', role_name)
FROM unnest(ARRAY['trips_svc', 'vision_svc', 'reports_svc', 'notifications_svc']) AS r(role_name)
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = role_name)
\gexec

GRANT trips_svc, vision_svc, reports_svc, notifications_svc TO zhurnal;

\echo 'Готово: роль zhurnal, базы zhurnal и zhurnal_test, роли модулей trips_svc, vision_svc, reports_svc, notifications_svc.'
