@echo off
rem Uruchamia dashboard Webinar Radar (http://localhost:8501). "start_dashboard.bat demo" = baza z --dry-run.
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Brak srodowiska .venv - najpierw uruchom: python install.py
  pause
  exit /b 1
)
if /i "%~1"=="demo" (
  ".venv\Scripts\python.exe" -m streamlit run dashboard.py -- --demo
) else (
  ".venv\Scripts\python.exe" -m streamlit run dashboard.py
)
if errorlevel 1 pause
