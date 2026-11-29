@echo off
setlocal
rem One-off setup for freedive-pose on Windows. Double-click me once.
rem The Windows counterpart of install.command.
cd /d "%~dp0"
echo Setting up freedive-pose...
echo.

rem The py launcher comes with every python.org install and, unlike a bare
rem "python", never lands on the Microsoft Store stub that a fresh Windows
rem ships under that name. So try it first, and plain python second.
set "PY="
py -3.14 --version >nul 2>nul && set "PY=py -3.14"
if not defined PY python --version >nul 2>nul && set "PY=python"
if not defined PY (
  echo Python 3.14 is missing.
  echo Install it from python.org and tick "Add python.exe to PATH",
  echo then double-click me again.
  pause
  exit /b 1
)
echo Using: %PY%

%PY% -m venv .venv
if errorlevel 1 (
  echo Could not create the environment.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" -m pip install --quiet --upgrade pip
".venv\Scripts\python.exe" -m pip install --quiet -r requirements.txt
if errorlevel 1 (
  echo Dependency install failed. Read requirements.txt for the pin notes.
  pause
  exit /b 1
)

where ffmpeg >nul 2>nul
if errorlevel 1 (
  echo NOTE: ffmpeg not found. The tool still works, with bigger, less portable files.
  echo For best results run:  winget install --id Gyan.FFmpeg -e
  echo and open a new window afterwards so it is found.
) else (
  echo ffmpeg found: good video output.
)

rem The drop folder is gitignored and therefore absent in a fresh copy.
if not exist videos mkdir videos
if not exist output mkdir output

echo.
echo Done. Put a training video in the videos folder and double-click analyse.bat.
pause
