"""Status harmonogramu systemowego (Windows Task Scheduler / launchd / systemd) dla dashboardu."""

from __future__ import annotations

import json
import subprocess
import sys
from datetime import datetime
from typing import Any

from dates import next_run_time, to_warsaw

TASK_NAME = "WebinarRadar"
LAUNCHD_LABEL = "pl.webinarradar.agent"
SYSTEMD_TIMER = "webinar-radar.timer"


def _run(cmd: list[str], timeout: int = 15) -> subprocess.CompletedProcess[str] | None:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError):
        return None


def _windows() -> dict[str, Any]:
    ps = (
        f"$t=Get-ScheduledTask -TaskName '{TASK_NAME}' -ErrorAction SilentlyContinue;"
        "if(-not $t){'{}';exit};$i=$t|Get-ScheduledTaskInfo;"
        "@{state=[string]$t.State;next=if($i.NextRunTime){$i.NextRunTime.ToString('o')}else{$null};"
        "last=if($i.LastRunTime){$i.LastRunTime.ToString('o')}else{$null};result=$i.LastTaskResult}|ConvertTo-Json -Compress"
    )
    res = _run(["powershell", "-NoProfile", "-Command", ps])
    if res is None or res.returncode != 0:
        return {"registered": None, "details": "Nie udało się odczytać Harmonogramu zadań"}
    data = json.loads(res.stdout.strip() or "{}")
    if not data:
        return {"registered": False, "details": f"Zadanie „{TASK_NAME}” nie jest zarejestrowane"}
    next_run = None
    if data.get("next"):
        try:
            next_run = to_warsaw(datetime.fromisoformat(data["next"]))
        except ValueError:
            pass
    return {"registered": True, "next_run": next_run, "details": f"Stan: {data.get('state')}, ostatni wynik: {data.get('result')}"}


def _macos() -> dict[str, Any]:
    res = _run(["launchctl", "list"])
    if res is None:
        return {"registered": None, "details": "Nie udało się odczytać launchctl"}
    registered = LAUNCHD_LABEL in res.stdout
    return {"registered": registered, "details": f"launchd: {LAUNCHD_LABEL}" + ("" if registered else " — brak")}


def _linux() -> dict[str, Any]:
    res = _run(["systemctl", "--user", "show", SYSTEMD_TIMER, "-p", "ActiveState", "-p", "NextElapseUSecRealtime"])
    if res is None or res.returncode != 0:
        return {"registered": None, "details": "Nie udało się odczytać systemd (systemctl --user)"}
    props = dict(line.split("=", 1) for line in res.stdout.splitlines() if "=" in line)
    registered = props.get("ActiveState") == "active"
    return {"registered": registered, "details": f"systemd: {SYSTEMD_TIMER} ({props.get('ActiveState', '?')})"}


def scheduler_status(now: datetime | None = None) -> dict[str, Any]:
    """{"registered": bool|None, "next_run": datetime, "details": str} — None = nie wiadomo."""
    if sys.platform == "win32":
        info = _windows()
    elif sys.platform == "darwin":
        info = _macos()
    else:
        info = _linux()
    if not info.get("next_run"):
        info["next_run"] = next_run_time(now)
    return info
