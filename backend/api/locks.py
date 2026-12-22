"""A simple lock file in the data folder, so two consultants sharing it (OneDrive / SharePoint) never run a write
job at the same time.

`<data folder>/.footprint.lock` is a small JSON file (host, user, pid, started_at, job) written when a dashboard
job starts (pipeline, optimisation, Center of Gravity run, ...) and removed when it ends. A job is refused while
a *fresh* lock held by someone else exists. A lock is stale (and taken over) when it is older than STALE_HOURS,
or when it was written on this computer by a process that no longer runs (e.g. a dashboard closed mid-run).

It is a courtesy lock, not a distributed one: OneDrive syncs the file within seconds, not instantly. Remove a lock
by hand with `python -m backend.api.locks --release` (or delete the file) once you know the other run has ended.
"""
from __future__ import annotations

import argparse
import contextlib
import getpass
import json
import os
import socket
from datetime import datetime, timedelta
from pathlib import Path

LOCK_NAME = ".footprint.lock"
STALE_HOURS = 6.0


class LockError(RuntimeError):
    """A fresh lock held by another process or computer."""


def _user() -> str:
    try:
        return getpass.getuser()
    except Exception:  # noqa: BLE001 — no user name available (some service accounts)
        return "unknown"


def owner(job: str = "") -> dict:
    return dict(host=socket.gethostname(), user=_user(), pid=os.getpid(),
                started_at=datetime.now().isoformat(timespec="seconds"), job=job)


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":   # os.kill(pid, 0) would terminate the process on Windows
        import ctypes
        k32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        h = k32.OpenProcess(0x1000, False, pid)   # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        code = ctypes.c_ulong()
        ok = k32.GetExitCodeProcess(h, ctypes.byref(code))
        k32.CloseHandle(h)
        return bool(ok) and code.value == 259   # STILL_ACTIVE
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def read(path: Path | str, now: datetime | None = None, stale_hours: float = STALE_HOURS) -> dict | None:
    """The lock's content with `age_hours`, `mine` (held by this process) and `stale`; None when there is none."""
    p = Path(path)
    if not p.exists():
        return None
    try:
        info = json.loads(p.read_text(encoding="utf-8"))
        started = datetime.fromisoformat(str(info.get("started_at")))
    except (OSError, ValueError, TypeError):
        return dict(host="?", user="?", pid=0, started_at="", job="", age_hours=None, mine=False, stale=True,
                    note="unreadable lock file")
    age = ((now or datetime.now()) - started) / timedelta(hours=1)
    same_host = info.get("host") == socket.gethostname()
    mine = same_host and int(info.get("pid") or 0) == os.getpid()
    dead_here = same_host and not mine and not _pid_alive(int(info.get("pid") or 0))
    return dict(info, age_hours=round(age, 2), mine=mine, stale=age >= stale_hours or dead_here)


def describe(info: dict) -> str:
    return (f"{info.get('user')} on {info.get('host')} has been running '{info.get('job') or 'a job'}' since "
            f"{info.get('started_at')}")


def acquire(path: Path | str, job: str = "", stale_hours: float = STALE_HOURS) -> dict:
    """Takes the lock, or raises LockError if someone else holds a fresh one. A stale lock is replaced."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    mine = owner(job)
    current = read(p, stale_hours=stale_hours)
    if current is not None and not current["stale"] and not current["mine"]:
        raise LockError(f"The data folder is in use: {describe(current)}. Wait until it ends (one run at a time "
                        f"on a shared folder), or remove {p} if you know that run has stopped.")
    tmp = p.with_name(f"{p.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(mine, indent=1), encoding="utf-8")
    os.replace(tmp, p)
    return mine


def release(path: Path | str, force: bool = False) -> bool:
    """Removes the lock if this process holds it (or always with force). True if a file was removed."""
    p = Path(path)
    current = read(p)
    if current is None or not (force or current["mine"]):
        return False
    with contextlib.suppress(FileNotFoundError):
        p.unlink()
    return True


def main(argv=None):
    from backend.paths import data_dir
    ap = argparse.ArgumentParser(description="Show or remove the lock of the data folder")
    ap.add_argument("--release", action="store_true", help="remove the lock, whoever holds it")
    args = ap.parse_args(argv)
    path = data_dir() / LOCK_NAME
    info = read(path)
    if info is None:
        print(f"No lock ({path})")
        return
    print(f"Lock {path}: {describe(info)}{' (stale)' if info['stale'] else ''}")
    if args.release:
        release(path, force=True)
        print("Lock removed.")


if __name__ == "__main__":
    main()
