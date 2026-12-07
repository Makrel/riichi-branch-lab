@echo off
cd /d "%~dp0"
set "PY=.venv\Scripts\python.exe"
if not exist "%PY%" goto setup
"%PY%" -c "import pyriichi, mahjong" >nul 2>&1
if errorlevel 1 goto setup
goto run

:setup
rem A venv copied from another computer is unusable; rebuild it from requirements.
if exist ".venv" rmdir /s /q ".venv"
python -m venv .venv
"%PY%" -m pip install -r requirements.txt

:run
"%PY%" server.py --port 8877