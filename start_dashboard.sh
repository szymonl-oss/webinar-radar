#!/usr/bin/env bash
# Uruchamia dashboard Webinar Radar (http://localhost:8501). "./start_dashboard.sh demo" = baza z --dry-run.
set -euo pipefail
cd "$(dirname "$0")"
[ -x .venv/bin/python ] || { echo "Brak .venv — najpierw uruchom: python3 install.py"; exit 1; }
if [ "${1:-}" = "demo" ]; then
  exec .venv/bin/python -m streamlit run dashboard.py -- --demo
else
  exec .venv/bin/python -m streamlit run dashboard.py
fi
