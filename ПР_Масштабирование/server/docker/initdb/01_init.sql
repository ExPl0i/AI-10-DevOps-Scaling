-- «Бортовой журнал», вариант Б. Выполняется контейнером один раз, при первом запуске с пустым томом данных.
-- Роль zhurnal и база zhurnal уже созданы по переменным POSTGRES_USER и POSTGRES_DB из compose.yaml.

-- База для тестов
CREATE DATABASE zhurnal_test OWNER zhurnal;

-- Роли модулей trips, vision, reports, notifications (задание З5 занятия Т3.Б1.1). Без входа по паролю: приложение
-- подключается как zhurnal и переключается на роль модуля командой SET ROLE. Роли общие для всего
-- сервера, поэтому работают и в базе zhurnal, и в zhurnal_test.
CREATE ROLE trips_svc NOLOGIN;
CREATE ROLE vision_svc NOLOGIN;
CREATE ROLE reports_svc NOLOGIN;
CREATE ROLE notifications_svc NOLOGIN;            -- сервис уведомлений (Т3.Б2.5)
GRANT trips_svc, vision_svc, reports_svc, notifications_svc TO zhurnal;
