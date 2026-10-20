#!/usr/bin/env bash
# Usuwa agenta launchd (dane i baza zostają).
set -euo pipefail
LABEL="pl.webinarradar.agent"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
rm -f "$PLIST"
echo "Usunięto $LABEL."
