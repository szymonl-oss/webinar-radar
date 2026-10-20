"""Klucz API nigdy nie może trafić do plików śledzonych przez gita."""

import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
KEY_RE = re.compile(r"sk-ant-[A-Za-z0-9_-]{10,}")


def test_env_example_has_empty_key():
    line = next(l for l in (ROOT / ".env.example").read_text(encoding="utf-8").splitlines()
                if l.startswith("ANTHROPIC_API_KEY="))
    assert line == "ANTHROPIC_API_KEY=", "Usuń klucz z .env.example — wklej go do .env (poza gitem)"


def test_no_api_key_in_tracked_files():
    try:
        files = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.split()
    except (OSError, subprocess.CalledProcessError):
        files = [str(p.relative_to(ROOT)) for p in ROOT.rglob("*") if p.is_file() and ".venv" not in p.parts]
    leaks = [f for f in files if (ROOT / f).is_file() and f != ".env"
             and KEY_RE.search((ROOT / f).read_text(encoding="utf-8", errors="ignore"))]
    assert not leaks, f"Klucz API w plikach repozytorium: {leaks}"
