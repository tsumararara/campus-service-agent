@echo off
chcp 65001 >nul
cd /d "%~dp0"
if not defined PORT set PORT=8765

set PYEXE=
where python >nul 2>nul && set PYEXE=python
if not defined PYEXE where py >nul 2>nul && set PYEXE=py

if not defined PYEXE (
  echo.
  echo   [ERROR] Python 3.9+ not found.
  echo.
  echo   Install from https://www.python.org/downloads/
  echo   and tick "Add Python to PATH" during setup.
  echo.
  pause
  exit /b 1
)

echo.
echo   Campus Service Agent  --  http://127.0.0.1:%PORT%/
echo   Keep this window open. Press Ctrl+C to stop.
echo.

start "" cmd /c "timeout /t 2 >nul & start http://127.0.0.1:%PORT%/"
%PYEXE% -m app.server
pause
