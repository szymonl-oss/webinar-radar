@echo off
rem Dwuklik: instalacja / aktualizacja Webinar Radar, a potem start dashboardu.
chcp 65001 >nul
cd /d "%~dp0"
set "PY="
where py >/dev/null 2>/dev/null && set "PY=py"
if not defined PY where python >/dev/null 2>/dev/null && set "PY=python"
if not defined PY (
  echo Nie znaleziono Pythona. Zainstaluj Python 3.11+ i zaznacz "Add python.exe to PATH".
  start "" https://www.python.org/downloads/
  pause
  exit /b 1
)
%PY% install.py
if errorlevel 1 (
  echo Instalacja nie powiodla sie - szczegoly powyzej.
  pause
  exit /b 1
)
start "" "%~dp0start_dashboard.bat"
