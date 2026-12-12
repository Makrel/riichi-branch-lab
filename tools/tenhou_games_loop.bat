@echo off
setlocal EnableExtensions
title Tenhou full-game queue - known IDs and local scc indexes
cd /d "%~dp0.."

set "PY=%~dp0..\release\.venv\Scripts\python.exe"
if not exist "%PY%" set "PY=python"

set "DATA_DIR=%~dp0..\datasets\tenhou-raw"
set "QUEUE=%DATA_DIR%\queue.txt"
set "MAX_GAMES=100"
set "DELAY_SEC=2"
rem Pause between batches; one download session is enforced by the lock.
set "WAIT_SEC=300"

if not exist "%DATA_DIR%" mkdir "%DATA_DIR%"
if not exist "%QUEUE%" (
    >"%QUEUE%" echo # Tenhou log IDs, one per line. Add your own/published IDs here.
)
set "LOG=%DATA_DIR%\games_loop.log"

echo.
echo Tenhou full-game queue
echo   data:      %DATA_DIR%
echo   queue:     %QUEUE%
echo   max/batch: %MAX_GAMES%
echo   delay:     %DELAY_SEC% sec/game
echo   wait:      %WAIT_SEC% sec between batches
echo   log:       %LOG%
echo You must put IDs into queue.txt. scb has NO full-log IDs.
echo scc (Houou) IDs can be extracted from local scc indexes automatically.
echo.

:loop
echo [%date% %time%] queue-scc...
>>"%LOG%" echo [%date% %time%] queue-scc...
"%PY%" "%~dp0tenhou_raw.py" --data-dir "%DATA_DIR%" queue-scc --out "%QUEUE%" --max 2000 >>"%LOG%" 2>&1

echo [%date% %time%] download-queue...
>>"%LOG%" echo [%date% %time%] download-queue...
"%PY%" "%~dp0tenhou_raw.py" --data-dir "%DATA_DIR%" download-queue --ids-file "%QUEUE%" --max %MAX_GAMES% --delay %DELAY_SEC% --acknowledge-tos >>"%LOG%" 2>&1
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" echo [%date% %time%] download-queue exit %RC%; see %LOG%

echo [%date% %time%] waiting %WAIT_SEC% sec...
timeout /t %WAIT_SEC% /nobreak >nul
goto loop