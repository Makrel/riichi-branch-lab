@echo off
setlocal EnableExtensions
title Tenhou raw index loop - Tokujou/Joukyuu metadata
cd /d "%~dp0.."

rem Python: project venv first, then system Python.
set "PY=%~dp0..\release\.venv\Scripts\python.exe"
if not exist "%PY%" set "PY=python"

rem All state is kept here, so restart resumes from the manifest/state.
set "DATA_DIR=%~dp0..\datasets\tenhou-raw"
rem Edit SINCE to limit the old daily index range (YYYYMMDD).
set "SINCE=20260101"
set "TYPES=scb"
set "MAX_FILES=24"
rem 20.5 minutes; Tenhou requires at least 20 minutes between index cycles.
set "WAIT_SEC=1230"

if not exist "%DATA_DIR%" mkdir "%DATA_DIR%"
set "LOG=%DATA_DIR%\loop.log"

echo.
echo Tenhou raw index loop
echo   data:       %DATA_DIR%
echo   since:      %SINCE%
echo   types:      %TYPES%
echo   max/cycle:  %MAX_FILES%
echo   pause:      %WAIT_SEC% sec
echo   log:        %LOG%
echo Close this window to stop; run again to resume.
echo.

:loop
echo [%date% %time%] sync-index...
>>"%LOG%" echo [%date% %time%] sync-index...
"%PY%" "%~dp0tenhou_raw.py" --data-dir "%DATA_DIR%" sync-index --since %SINCE% --types %TYPES% --max-files %MAX_FILES% --include-old --acknowledge-tos >>"%LOG%" 2>&1
set "RC=%ERRORLEVEL%"

if "%RC%"=="0" (
    echo [%date% %time%] parse scb...
    >>"%LOG%" echo [%date% %time%] parse scb...
    "%PY%" "%~dp0tenhou_raw.py" --data-dir "%DATA_DIR%" parse --tiers tokujou,joukyuu >>"%LOG%" 2>&1
) else (
    echo [%date% %time%] sync-index exit code %RC%; see %LOG%
)

echo [%date% %time%] waiting %WAIT_SEC% sec...
timeout /t %WAIT_SEC% /nobreak >nul
goto loop