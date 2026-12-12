@echo off
setlocal EnableExtensions EnableDelayedExpansion
cd /d "%~dp0.."

rem Conservative wrapper for Mahjong Soul Gold replay download.
rem One authorized account only. No CAPTCHA solving, no multi-account rotation,
rem no IP rotation. Stops on CAPTCHA/rate-limit/auth errors.
rem
rem Prepare:
rem   1) datasets\mjs-gold\accounts.txt  - exactly one authorized MJS email
rem   2) datasets\mjs-gold\todo.txt      - UUIDs of suitable Gold games
rem   3) tenhou-scraper in PATH or tools\bin\tenhou-scraper.exe
rem
rem The todo list is produced by tools\mjs_gold_select.py from an authorized
rem amae-koromo export, or by an official export.

set "DATA=datasets\mjs-gold"
set "SCRAPER=%TENHOU_SCRAPER%"
if not defined SCRAPER if exist "tools\bin\tenhou-scraper.exe" set "SCRAPER=tools\bin\tenhou-scraper.exe"
if not defined SCRAPER for %%I in (tenhou-scraper.exe) do if not "%%~$PATH:I"=="" set "SCRAPER=%%~$PATH:I"
if not defined SCRAPER (
  echo ERROR: tenhou-scraper.exe not found.
  echo Build https://github.com/NikkeTryHard/tenhou-to-mjai and put the binary
  echo in tools\bin\ or set TENHOU_SCRAPER to its full path.
  exit /b 1
)

if not exist "%DATA%" mkdir "%DATA%"
if not exist "%DATA%\accounts.txt" (
  > "%DATA%\accounts.txt" echo # one authorized Mahjong Soul email on the next line
  >> "%DATA%\accounts.txt" echo # you@example.com
  echo Created %DATA%\accounts.txt
  echo Put exactly one authorized account email there, then run again.
  exit /b 1
)
if not exist "%DATA%\todo.txt" (
  echo ERROR: %DATA%\todo.txt is missing.
  echo Build it with tools\mjs_gold_select.py from an authorized amae export,
  echo or provide an official UUID export.
  exit /b 1
)

if not defined MJS_PASSWORD (
  echo The password is used only for this process and is not written to disk.
  set /p "MJS_PASSWORD=Mahjong Soul password: "
)
if not defined MJS_PASSWORD (
  echo ERROR: MJS_PASSWORD is empty.
  exit /b 1
)

rem Safety defaults. The Python script enforces delay >= 1000 ms and a hard
rem cap of 20000 games/day. 5000/day is still a lot; lower it for a new account.
set "DELAY_MS=2500"
set "MAX_PER_RUN=200"
set "MAX_PER_DAY=5000"
set "WAIT_SEC=600"

echo.
echo Safe mode: one account, %DELAY_MS% ms/game, %MAX_PER_RUN%/run, %MAX_PER_DAY%/day.
echo Stop the window to pause; rerun to resume from completed.log.
echo.

:loop
python tools\mjs_gold_download.py run ^
  --scraper "%SCRAPER%" ^
  --accounts "%DATA%\accounts.txt" ^
  --todo "%DATA%\todo.txt" ^
  --completed "%DATA%\completed.log" ^
  --state "%DATA%\state.json" ^
  --output "%DATA%\raw" ^
  --mjai-output "%DATA%\mjai" ^
  --server en ^
  --delay-ms %DELAY_MS% ^
  --max-per-run %MAX_PER_RUN% ^
  --max-per-day %MAX_PER_DAY% ^
  --password-env MJS_PASSWORD ^
  --convert
set "RC=%ERRORLEVEL%"

if "%RC%"=="0" goto wait
if "%RC%"=="1" goto config_error
if "%RC%"=="2" goto challenge
if "%RC%"=="3" goto auth_error
if "%RC%"=="4" goto scraper_error
goto other_error

:wait
rem Long pause reduces the request rate and keeps the session gentle.
timeout /t %WAIT_SEC% /nobreak >nul
goto loop

:challenge
echo.
echo STOP: CAPTCHA or rate limit detected. Do not retry automatically.
echo Wait, then obtain authorized amae/MJS access if this repeats.
exit /b 2

:auth_error
echo.
echo STOP: authentication failed. Check the single authorized account.
exit /b 3

:scraper_error
echo.
echo STOP: scraper failed. See %DATA%\logs\download-*.log.
exit /b 4

:config_error
echo.
echo STOP: configuration error. Fix the message above and rerun.
exit /b 1

:other_error
echo.
echo STOP: unexpected exit code %RC%.
exit /b %RC%