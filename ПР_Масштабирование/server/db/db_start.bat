@echo off
chcp 65001 > nul
rem Монолит «Бортовой журнал», вариант А (как в Т4.Б1.4 9 класса). Запуск сервера PostgreSQL перед занятием. Журнал сервера – в файле server.log папки данных.
call "%~dp0db_env.bat"
"%PGBIN%\pg_ctl" -D "%PGDATA%" -l "%PGDATA%\server.log" -o "-p %PGPORT%" start
