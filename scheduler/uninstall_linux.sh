#!/usr/bin/env bash
# Usuwa systemd user timer (dane i baza zostają).
set -euo pipefail
UNIT_DIR="$HOME/.config/systemd/user"
systemctl --user disable --now webinar-radar.timer 2>/dev/null || true
rm -f "$UNIT_DIR/webinar-radar.timer" "$UNIT_DIR/webinar-radar.service"
systemctl --user daemon-reload || true
echo "Usunięto webinar-radar.timer."
