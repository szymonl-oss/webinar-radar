@echo off
rem Dwuklik: instalacja / aktualizacja Webinar Radar, a potem start dashboardu.
chcp 65001 >nul
cd /d "%~dp0"
if not exist "%~dp0install.py" (
  echo Brak plikow projektu obok INSTALUJ.bat.
  echo Rozpakuj pobrany ZIP: prawy klik na pliku .zip - "Wyodrebnij wszystkie",
  echo a potem uruchom INSTALUJ.bat z rozpakowanego folderu.
  pause
  exit /b 1
)
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0tools\instaluj.ps1"
echo.
pause
