@echo off
cd /d "%~dp0"
where py >nul 2>nul
if not errorlevel 1 (
  py -3 "plugins\astra-lean\studio\server.py"
) else (
  python "plugins\astra-lean\studio\server.py"
)
if errorlevel 1 pause
