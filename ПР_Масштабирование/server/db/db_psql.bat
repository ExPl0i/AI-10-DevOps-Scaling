@echo off
chcp 65001 > nul
rem Монолит «Бортовой журнал», вариант А (как в Т4.Б1.4 9 класса). Консольный клиент psql от имени zhurnal в базе zhurnal.
rem Дополнительные параметры передаются psql, например: db\db_psql.bat -c "SELECT * FROM trips"
call "%~dp0db_env.bat"
"%PGBIN%\psql" -h 127.0.0.1 -p %PGPORT% -U zhurnal -d zhurnal %*
