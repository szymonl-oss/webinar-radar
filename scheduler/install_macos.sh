#!/usr/bin/env bash
# Rejestruje agenta launchd, który codziennie o 9:00, przy zalogowaniu (RunAtLoad) i co godzinę sprawdza,
# czy szukanie jest należne. run_agent.py --if-needed szuka domyślnie co tydzień (poniedziałek 9:00;
# zmienisz w dashboardzie) i nadrabia pominięty termin, najwyżej raz na cykl.
set -euo pipefail
LABEL="pl.webinarradar.agent"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PY="$ROOT/.venv/bin/python"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
[ -x "$PY" ] || { echo "Brak $PY — najpierw uruchom: python3 install.py"; exit 1; }
mkdir -p "$HOME/Library/LaunchAgents" "$ROOT/logs"

cat > "$PLIST" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key>
  <array><string>$PY</string><string>$ROOT/run_agent.py</string><string>--if-needed</string></array>
  <key>WorkingDirectory</key><string>$ROOT</string>
  <key>StartCalendarInterval</key><dict><key>Hour</key><integer>9</integer><key>Minute</key><integer>0</integer></dict>
  <key>StartInterval</key><integer>3600</integer>
  <key>RunAtLoad</key><true/>
  <key>StandardOutPath</key><string>$ROOT/logs/launchd.out.log</string>
  <key>StandardErrorPath</key><string>$ROOT/logs/launchd.err.log</string>
</dict>
</plist>
PLIST

launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$PLIST"
echo "Zarejestrowano $LABEL ($PLIST). Sprawdź: launchctl print gui/$(id -u)/$LABEL"
