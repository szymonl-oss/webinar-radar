#!/usr/bin/env bash
# Rejestruje systemd user timer, który sprawdza codziennie 9:00 (Europe/Warsaw), co godzinę do 21:00 i 2 min po
# zalogowaniu, czy szukanie jest należne (Persistent=true nadrabia pominięte uruchomienia). O tym, czy szukać,
# decyduje --if-needed: domyślnie co tydzień w poniedziałek 9:00 (zmienisz w dashboardzie), raz na cykl.
# Alternatywa bez systemd (cron):  0 9-21 * * * cd "<katalog>" && .venv/bin/python run_agent.py --if-needed
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PY="$ROOT/.venv/bin/python"
UNIT_DIR="$HOME/.config/systemd/user"
[ -x "$PY" ] || { echo "Brak $PY — najpierw uruchom: python3 install.py"; exit 1; }
mkdir -p "$UNIT_DIR"

cat > "$UNIT_DIR/webinar-radar.service" <<UNIT
[Unit]
Description=New Business Webinar Radar (run_agent.py --if-needed)
Wants=network-online.target
After=network-online.target

[Service]
Type=oneshot
WorkingDirectory=$ROOT
ExecStart=$PY $ROOT/run_agent.py --if-needed
UNIT

cat > "$UNIT_DIR/webinar-radar.timer" <<UNIT
[Unit]
Description=Webinar Radar — sprawdzanie terminu szukania

[Timer]
OnCalendar=*-*-* 09:00:00 Europe/Warsaw
OnCalendar=*-*-* 10..21:00:00 Europe/Warsaw
OnStartupSec=2min
Persistent=true

[Install]
WantedBy=timers.target
UNIT

systemctl --user daemon-reload
systemctl --user enable --now webinar-radar.timer
systemctl --user list-timers webinar-radar.timer --no-pager || true
echo "Zarejestrowano webinar-radar.timer."
