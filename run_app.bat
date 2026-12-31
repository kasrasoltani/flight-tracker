@echo off
rem Starts Flight Finder and restarts it if it ever stops.
cd /d %~dp0
:loop
".venv\Scripts\python.exe" app.py
echo Flight Finder stopped. Restarting in 10 seconds...
timeout /t 10 /nobreak >nul
goto loop
