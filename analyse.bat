@echo off
setlocal enabledelayedexpansion
rem The drop-folder runner on Windows. Double-click me and every new video in
rem videos\ gets analysed. Already-analysed videos (any output for them in
rem output\) are skipped, so running me again only does the new ones.
rem The Windows counterpart of analyse.command.
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
  echo No environment yet. Double-click install.bat first.
  pause
  exit /b 1
)

rem Windows matches file names without regard to case, so *.mp4 also finds
rem .MP4. Listing both would offer every file twice.
set /a new_count=0
for %%V in (videos\*.mp4 videos\*.mov) do (
  set "name=%%~nV"
  if exist "output\!name!-*" (
    rem already analysed, including overlay-only runs below the step-0 gate
  ) else (
    echo === Analysing: !name! ===
    ".venv\Scripts\python.exe" analyse.py "%%V"
    if errorlevel 1 echo FAILED: !name!, see the message above.
    set /a new_count+=1
    rem The report is what a coach reads, so open it rather than a folder.
    if exist "output\!name!-report.html" start "" "output\!name!-report.html"
  )
)

if !new_count!==0 (
  echo Nothing new to analyse. Put a video in videos\ and run me again.
) else (
  echo.
  echo Done: !new_count! video^(s^) analysed.
  start "" output
)
pause
