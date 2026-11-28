@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo Starting the local-only application. Keep this window open.
python web.py --open-browser
if errorlevel 1 (
  echo.
  echo Start failed. Install the dependencies in requirements.txt or check port 8000.
  pause
)
