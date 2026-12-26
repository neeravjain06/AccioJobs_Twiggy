@echo off
rem Starts the local database and the backend. Keep this window open.
cd /d "%~dp0"
set PG="C:\Program Files\PostgreSQL\16\bin\pg_ctl.exe"
%PG% status -D .pgdata >nul 2>&1 || %PG% start -w -D .pgdata -l .pgdata\server.log
cd backend
.venv\Scripts\python.exe -m uvicorn app.main:app --timeout-keep-alive 75 %*
pause
