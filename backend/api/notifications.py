"""Activity feed shown under the bell of the top bar.

Events are appended to `<data>/notifications.jsonl` (one JSON object per line), so two consultants sharing a
OneDrive data folder see each other's activity: new or changed client files, data updates (automatic or manual),
optimisation runs, PowerPoint packs, Center of Gravity runs, failures. Read state is kept per browser (the last
time the panel was opened), not on the server. The file is capped at `MAX_EVENTS` lines."""
from __future__ import annotations

import getpass
import json
import socket
import threading
import uuid
from datetime import datetime
from pathlib import Path

FILE = "_system/notifications.jsonl"
MAX_EVENTS = 300
_lock = threading.Lock()

JOB_TITLES = {
    "pipeline": ("Data updated", "Data update failed"),
    "demo_data": ("Demo data regenerated", "Demo data generation failed"),
    "optimise": ("Optimisation finished", "Optimisation failed"),
    "sensitivity": ("Sensitivity analysis finished", "Sensitivity analysis failed"),
    "report": ("PowerPoint pack ready", "PowerPoint pack failed"),
    "check": ("Reproducibility check finished", "Reproducibility check failed"),
    "center_of_gravity": ("Center of Gravity run finished", "Center of Gravity run failed"),
}
JOB_LINKS = {"pipeline": "quality", "demo_data": "overview", "optimise": "results", "sensitivity": "results",
             "report": "library", "check": "results", "center_of_gravity": "cog"}


def _user() -> str:
    try:
        return getpass.getuser()
    except Exception:  # noqa: BLE001
        return "?"


def log(data: Path | str, kind: str, title: str, detail: str = "", level: str = "info", link: str = "") -> dict:
    """level: info | success | warning | error. link: dashboard page id (hash) to open."""
    ev = dict(id=uuid.uuid4().hex[:10], ts=datetime.now().isoformat(timespec="seconds"), kind=kind, title=title,
              detail=detail, level=level, link=link, user=_user(), host=socket.gethostname())
    p = Path(data) / FILE
    with _lock:
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            lines = p.read_text(encoding="utf-8").splitlines() if p.exists() else []
            lines = (lines + [json.dumps(ev, ensure_ascii=False)])[-MAX_EVENTS:]
            p.write_text("\n".join(lines) + "\n", encoding="utf-8")
        except OSError:
            pass     # the feed is a convenience: never break a job for it
    return ev


def read(data: Path | str, limit: int = 60) -> list[dict]:
    p = Path(data) / FILE
    if not p.exists():
        return []
    out = []
    for line in p.read_text(encoding="utf-8").splitlines()[-limit:]:
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out[::-1]          # newest first


def job_finished(data: Path | str, kind: str, scenario: str | None, status: str, trigger: str = "",
                 seconds: float | None = None) -> dict:
    ok_t, ko_t = JOB_TITLES.get(kind, (f"{kind} finished", f"{kind} failed"))
    bits = [x for x in (scenario, trigger, f"{seconds:.0f} s" if seconds is not None else "") if x]
    return log(data, f"job_{kind}", ok_t if status == "done" else ko_t, " · ".join(bits),
               "success" if status == "done" else "error", JOB_LINKS.get(kind, "overview"))
