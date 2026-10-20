"""Jednorazowa instalacja Webinar Radar.

    python install.py            # interaktywnie
    python install.py --yes      # bez pytań (harmonogram i skrót: tak; klucz API wklej potem do .env)

Kroki: .venv → zależności → .env (klucz API) → baza → test --dry-run → harmonogram → skrót na pulpicie.
Uruchamiaj zwykłym Pythonem 3.11+ (nie z .venv).
"""

from __future__ import annotations

import argparse
import getpass
import os
import shutil
import subprocess
import sys
import venv
from datetime import datetime
from pathlib import Path
from typing import IO, Any

ROOT = Path(__file__).resolve().parent
LOG_PATH = ROOT / "logs" / "install.log"
VENV = ROOT / ".venv"
IS_WIN = os.name == "nt"
VENV_PY = VENV / ("Scripts/python.exe" if IS_WIN else "bin/python")


def step(msg: str) -> None:
    print(f"\n==> {msg}", flush=True)


def ask(question: str, default: bool, assume_yes: bool) -> bool:
    if assume_yes:
        return default
    suffix = " [T/n] " if default else " [t/N] "
    try:
        answer = input(question + suffix).strip().lower()
    except EOFError:  # brak konsoli / zamknięte wejście → odpowiedź domyślna
        print()
        return default
    if not answer:
        return default
    return answer in ("t", "tak", "y", "yes")


class _Tee:
    """Kopia wszystkiego, co widać w oknie, do logs/install.log (klucz API wpisywany jest przez getpass — nie trafia do logu)."""

    def __init__(self, *streams: Any) -> None:
        self.streams = [s for s in streams if s is not None]

    def write(self, text: str) -> int:
        for s in self.streams:
            s.write(text)
            s.flush()
        return len(text)

    def flush(self) -> None:
        for s in self.streams:
            s.flush()


def start_log(path: Path = LOG_PATH) -> IO[str]:
    path.parent.mkdir(parents=True, exist_ok=True)
    log = open(path, "a", encoding="utf-8")
    log.write(f"\n===== install.py {datetime.now().isoformat(timespec='seconds')} · Python {sys.version.split()[0]}"
              f" · {sys.executable} =====\n")
    sys.stdout = _Tee(sys.__stdout__, log)  # type: ignore[assignment]
    sys.stderr = _Tee(sys.__stderr__, log)  # type: ignore[assignment]
    return log


def run(cmd: list[str]) -> int:
    """Uruchamia polecenie, pokazując i logując jego wyjście linia po linii."""
    print("   $", " ".join(str(c) for c in cmd), flush=True)
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    proc = subprocess.Popen([str(c) for c in cmd], cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, encoding="utf-8", errors="replace", env=env)
    assert proc.stdout is not None
    for line in proc.stdout:
        print(line, end="", flush=True)
    return proc.wait()


def ensure_python() -> None:
    if sys.version_info < (3, 11):
        sys.exit(f"Wymagany Python 3.11+, masz {sys.version.split()[0]}. Pobierz z https://www.python.org/downloads/")


def create_venv() -> None:
    step("Środowisko .venv")
    if VENV_PY.exists():
        print("   .venv już istnieje")
        return
    venv.EnvBuilder(with_pip=True).create(VENV)


def install_requirements() -> None:
    step("Instalacja zależności (requirements.txt) — może potrwać kilka minut")
    if run([VENV_PY, "-m", "pip", "install", "--upgrade", "pip"]) != 0:
        print("   (aktualizacja pip nie powiodła się — kontynuuję)")
    if run([VENV_PY, "-m", "pip", "install", "-r", ROOT / "requirements.txt"]) != 0:
        sys.exit("Instalacja zależności nie powiodła się. Sprawdź połączenie z internetem i spróbuj ponownie.")


def setup_env(assume_yes: bool) -> None:
    step("Plik .env z kluczem API")
    env_path, example = ROOT / ".env", ROOT / ".env.example"
    if not env_path.exists():
        shutil.copy(example, env_path)
        print("   Skopiowano .env.example → .env")
    content = env_path.read_text(encoding="utf-8")
    has_key = any(line.startswith("ANTHROPIC_API_KEY=") and line.split("=", 1)[1].strip()
                  for line in content.splitlines())
    if has_key:
        print("   Klucz API już ustawiony w .env")
        return
    if assume_yes:
        print("   UWAGA: wklej klucz do pliku .env (ANTHROPIC_API_KEY=...) przed pierwszym przebiegiem.")
        return
    key = getpass.getpass("   Wklej klucz ANTHROPIC_API_KEY (znaki nie będą widoczne; Enter = później): ").strip()
    if not key:
        print("   Pominięto — uzupełnij .env przed pierwszym przebiegiem.")
        return
    lines = [f"ANTHROPIC_API_KEY={key}" if l.startswith("ANTHROPIC_API_KEY=") else l for l in content.splitlines()]
    if not any(l.startswith("ANTHROPIC_API_KEY=") for l in lines):
        lines.append(f"ANTHROPIC_API_KEY={key}")
    env_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("   Zapisano klucz w .env (plik jest w .gitignore).")


def create_database() -> None:
    step("Baza danych webinars.db")
    code = "from database import Database; db = Database(); print('   ', db.path); db.close()"
    if run([VENV_PY, "-c", code]) != 0:
        sys.exit("Nie udało się utworzyć bazy.")


def dry_run_test() -> None:
    step("Test: run_agent.py --dry-run (fixture'y, bez internetu i bez kosztów; baza demo)")
    if run([VENV_PY, "run_agent.py", "--dry-run"]) != 0:
        sys.exit("Test --dry-run nie powiódł się — zobacz logs/agent.log.")
    print("   OK. Podgląd danych demo: start_dashboard demo")


def register_scheduler(assume_yes: bool) -> None:
    step("Harmonogram systemowy (domyślnie co tydzień w poniedziałek o 9:00 + nadrabianie po zalogowaniu/wybudzeniu)")
    if not ask("   Zarejestrować harmonogram?", True, assume_yes):
        print("   Pominięto. Możesz to zrobić później — patrz README.")
        return
    if IS_WIN:
        wake = ask("   Wybudzać komputer z uśpienia o 9:00 w dniu szukania?", False, assume_yes)
        cmd = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
               ROOT / "scheduler" / "install_windows.ps1"] + (["-WakeToRun"] if wake else [])
    elif sys.platform == "darwin":
        cmd = ["bash", ROOT / "scheduler" / "install_macos.sh"]
    else:
        cmd = ["bash", ROOT / "scheduler" / "install_linux.sh"]
    if run(cmd) != 0:
        print("   Nie udało się zarejestrować harmonogramu — uruchom skrypt ręcznie (README).")


def create_shortcut(assume_yes: bool) -> None:
    step("Skrót do dashboardu na pulpicie")
    if not ask("   Utworzyć skrót „Webinar Radar” na pulpicie?", True, assume_yes):
        return
    if IS_WIN:
        target = ROOT / "start_dashboard.bat"
        ps = (
            "$d=[Environment]::GetFolderPath('Desktop');"
            "$s=(New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path $d 'Webinar Radar.lnk'));"
            f"$s.TargetPath='{target}';$s.WorkingDirectory='{ROOT}';"
            "$s.WindowStyle=7;$s.Description='New Business Webinar Radar';$s.Save()"
        )
        if run(["powershell", "-NoProfile", "-Command", ps]) == 0:
            print("   Utworzono skrót na pulpicie.")
        return
    desktop = Path.home() / "Desktop"
    desktop.mkdir(exist_ok=True)
    if sys.platform == "darwin":
        link = desktop / "Webinar Radar.command"
        link.write_text(f'#!/bin/bash\ncd "{ROOT}" && ./start_dashboard.sh\n', encoding="utf-8")
    else:
        link = desktop / "webinar-radar.desktop"
        link.write_text(
            "[Desktop Entry]\nType=Application\nName=Webinar Radar\n"
            f'Exec=bash -c "cd \\"{ROOT}\\" && ./start_dashboard.sh"\nTerminal=true\n', encoding="utf-8")
    link.chmod(0o755)
    print(f"   Utworzono {link}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Instalacja Webinar Radar")
    parser.add_argument("--yes", action="store_true", help="odpowiedz domyślnie na wszystkie pytania")
    args = parser.parse_args()
    start_log()
    ensure_python()
    create_venv()
    install_requirements()
    setup_env(args.yes)
    create_database()
    dry_run_test()
    register_scheduler(args.yes)
    create_shortcut(args.yes)
    step("Gotowe!")
    print("   Dashboard: start_dashboard" + (".bat" if IS_WIN else ".sh") + " (lub skrót na pulpicie) → http://localhost:8501")
    print("   Pierwszy prawdziwy przebieg: przycisk „Uruchom przebieg teraz” w ⚙️ Ustawieniach albo")
    print(f"   {VENV_PY.relative_to(ROOT)} run_agent.py")


if __name__ == "__main__":
    main()
