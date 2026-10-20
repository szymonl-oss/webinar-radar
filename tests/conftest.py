"""Wspólne fixture'y: każda sesja testów pracuje na tymczasowej bazie i katalogu logów."""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# Ustawiane przed importem config, żeby testy nigdy nie dotknęły prawdziwej bazy.
_tmp = Path(tempfile.mkdtemp(prefix="webinar-radar-tests-"))
os.environ.setdefault("WEBINAR_RADAR_DB", str(_tmp / "session.db"))
os.environ.setdefault("WEBINAR_RADAR_LOG_DIR", str(_tmp / "logs"))
os.environ.setdefault("WEBINAR_RADAR_LOCK", str(_tmp / "run.lock"))
os.environ.pop("ANTHROPIC_API_KEY", None)

import pytest  # noqa: E402


@pytest.fixture
def db_path(tmp_path: Path) -> Path:
    """Świeża ścieżka do pustej bazy SQLite dla pojedynczego testu."""
    return tmp_path / "test.db"
