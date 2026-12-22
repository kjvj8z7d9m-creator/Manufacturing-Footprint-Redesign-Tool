"""Background jobs launched from the dashboard: pipeline steps and optimisation runs.

Each job runs the same commands as the terminal (`python -m backend.…`) in a subprocess, one job at a time,
and keeps its log so the dashboard can show progress. Nothing here bypasses the gate of the optimisation.
The subprocesses get the dashboard's data folder (FOOTPRINT_DATA_DIR), and a job holds the data folder's lock
file while it runs (backend/api/locks.py), so two consultants sharing a folder never run at the same time.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from backend.paths import ENV_VAR, data_dir

from . import locks, notifications

PIPELINE = [["backend.ingestion.run"], ["backend.quality.run"], ["backend.model.run"]]
DEMO_DATA = [["demo_data_generator.messy"], ["demo_data_generator.client_answers"], ["demo_data_generator.benchmarks"],
             ["demo_data_generator.greenfield_focus"]]


def commands(kind: str, scenario: str | None = None, allow_not_ready: bool = False,
             parent: str | None = None, settings: dict | None = None) -> list[list[str]]:
    if kind == "pipeline":
        return PIPELINE
    if kind == "demo_data":
        return DEMO_DATA + PIPELINE
    if kind == "optimise":
        args = ["backend.optimization.run"] + (["--all"] if scenario in (None, "", "all") else ["--scenario", scenario])
        if parent:
            if scenario in (None, "", "all"):
                raise ValueError("a rerun from a parent run needs one scenario, not all")
            args += ["--parent", parent]
        if settings:
            from backend.optimization.run import check_settings
            args += ["--settings", json.dumps(check_settings(settings), sort_keys=True)]
        return [args + (["--allow-not-ready"] if allow_not_ready else [])]
    if kind == "sensitivity":
        return [["backend.optimization.sensitivity", "--scenario", scenario or "opti"]]
    if kind == "report":
        return [["backend.reporting.deck"]]
    if kind == "check":
        return [["backend.optimization.check", "--scenario", scenario or "opti"]]
    if kind == "center_of_gravity":   # `scenario` carries the settings spec, e.g. "n_sites=6;transport_only=1"
        from backend.location.run import job_args
        return [["backend.location.run", *job_args(scenario)]]
    raise ValueError(f"unknown job kind '{kind}' (pipeline, demo_data, optimise, check, sensitivity, report, "
                     "center_of_gravity)")


@dataclass
class Job:
    id: str
    kind: str
    scenario: str | None
    steps: list[list[str]]
    status: str = "queued"          # queued | running | done | failed
    started_at: str = ""
    finished_at: str = ""
    current_step: str = ""
    return_code: int | None = None
    log: list[str] = field(default_factory=list)
    trigger: str = ""               # "" (a person clicked) | "automatic — <reason>"

    def view(self, tail: int = 200) -> dict:
        return dict(id=self.id, kind=self.kind, scenario=self.scenario, status=self.status,
                    started_at=self.started_at, finished_at=self.finished_at, current_step=self.current_step,
                    return_code=self.return_code, steps=[" ".join(s) for s in self.steps], log=self.log[-tail:])


class JobManager:
    def __init__(self, root: Path, data: Path | None = None):
        self.root = Path(root)
        self.data = Path(data) if data is not None else data_dir(self.root)
        self.lock_path = self.data / locks.LOCK_NAME
        self.jobs: dict[str, Job] = {}
        self._lock = threading.Lock()

    def running(self) -> Job | None:
        return next((j for j in self.jobs.values() if j.status in ("queued", "running")), None)

    def start(self, kind: str, scenario: str | None = None, allow_not_ready: bool = False,
              parent: str | None = None, settings: dict | None = None) -> Job:
        with self._lock:
            busy = self.running()
            if busy:
                raise RuntimeError(f"A job is already running ({busy.kind}, {busy.id})")
            job = Job(uuid.uuid4().hex[:8], kind, scenario, commands(kind, scenario, allow_not_ready, parent, settings))
            try:
                locks.acquire(self.lock_path, f"{kind}{' ' + scenario if scenario else ''} ({job.id})")
            except locks.LockError as e:
                raise RuntimeError(str(e)) from e
            self.jobs[job.id] = job
        threading.Thread(target=self._run, args=(job,), daemon=True).start()
        return job

    def _run(self, job: Job):
        job.status, job.started_at = "running", datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        env = {**os.environ, "PYTHONPATH": str(self.root), "PYTHONUNBUFFERED": "1", ENV_VAR: str(self.data)}
        status = "done"
        try:
            for step in job.steps:
                job.current_step = " ".join(step)
                job.log.append(f"$ python -m {job.current_step}")
                proc = subprocess.Popen([sys.executable, "-m", *step], cwd=self.root, env=env, text=True,
                                        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, bufsize=1)
                assert proc.stdout is not None   # stdout=PIPE above
                for line in proc.stdout:
                    job.log.append(line.rstrip("\n"))
                job.return_code = proc.wait()
                if job.return_code != 0:
                    status = "failed"
                    break
        except Exception as e:  # noqa: BLE001 — reported to the dashboard
            job.log.append(f"ERROR: {e}")
            status = "failed"
        finally:
            locks.release(self.lock_path)   # before the status changes: a finished job never holds the lock
        job.finished_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        job.status = status
        secs = (datetime.strptime(job.finished_at, "%Y-%m-%d %H:%M:%S")
                - datetime.strptime(job.started_at, "%Y-%m-%d %H:%M:%S")).total_seconds()
        notifications.job_finished(self.data, job.kind, job.scenario, status, job.trigger, secs)
