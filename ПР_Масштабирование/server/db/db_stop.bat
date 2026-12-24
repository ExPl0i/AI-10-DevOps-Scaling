@echo off
chcp 65001 > nul
rem Монолит «Бортовой журнал», вариант А (как в Т4.Б1.4 9 класса). Остановка сервера PostgreSQL после занятия.
call "%~dp0db_env.bat"
"%PGBIN%\pg_ctl" -D "%PGDATA%" stop
