"""Data folder resolution (backend/paths.py) and the lock file of a shared data folder (backend/api/locks.py)."""
from __future__ import annotations

import json
import os
import shutil
import socket
import time
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend import paths
from backend.api import locks
from backend.api.app import create_app
from backend.api.jobs import JobManager
from demo_data_generator.messy import ClientDataPresent, check_safe_target


# ---------------------------------------------------------------- resolution
def test_default_is_the_repo_data_folder(tmp_path, monkeypatch):
    monkeypatch.delenv(paths.ENV_VAR, raising=False)
    assert paths.configured_data_dir(tmp_path) == (tmp_path / "data", "default")
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "project.yaml").write_text("excluded_deliveries: []\n", encoding="utf-8")
    assert paths.data_dir(tmp_path) == tmp_path / "data"          # no data_dir key: default


def test_env_var_wins_and_expands_home(tmp_path, monkeypatch):
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "project.yaml").write_text("data_dir: from_yaml\n", encoding="utf-8")
    monkeypatch.setenv(paths.ENV_VAR, str(tmp_path / "shared"))
    assert paths.configured_data_dir(tmp_path) == (tmp_path / "shared", "env")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setenv(paths.ENV_VAR, "~/OneDrive - Team/client-x")
    assert paths.data_dir(tmp_path) == tmp_path / "OneDrive - Team" / "client-x"


def test_project_yaml_used_when_env_var_unset(tmp_path, monkeypatch):
    monkeypatch.delenv(paths.ENV_VAR, raising=False)
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "project.yaml").write_text("excluded_deliveries: []\ndata_dir: ../client-data\n",
                                                      encoding="utf-8")
    assert paths.configured_data_dir(tmp_path) == (tmp_path / "../client-data", "project.yaml")
    monkeypatch.setenv(paths.ENV_VAR, "  ")          # blank = unset
    assert paths.configured_data_dir(tmp_path)[1] == "project.yaml"


def test_config_paths_map_data_prefix_to_the_data_folder(tmp_path, monkeypatch):
    monkeypatch.setenv(paths.ENV_VAR, str(tmp_path / "d"))
    assert paths.data_path("data/raw", tmp_path) == tmp_path / "d" / "01_client_files"
    assert paths.data_path("data/raw/01.xlsx", tmp_path, data=tmp_path / "x") == tmp_path / "x" / "01_client_files" / "01.xlsx"
    assert paths.data_path("config/site_aliases.csv", tmp_path) == tmp_path / "config" / "site_aliases.csv"
    assert paths.data_path("database/x.csv", tmp_path) == tmp_path / "database" / "x.csv"   # only the "data" part
    assert paths.data_path(tmp_path / "abs.xlsx", tmp_path) == tmp_path / "abs.xlsx"
    assert paths.display(tmp_path / "d" / "01_client_files", tmp_path) == str(Path("data") / "01_client_files")
    assert paths.display(Path("/elsewhere/file.xlsx"), tmp_path) == str(Path("/elsewhere/file.xlsx"))


def test_state_of_the_data_folder(tmp_path, monkeypatch):
    monkeypatch.setenv(paths.ENV_VAR, str(tmp_path))
    assert paths.state() == "empty"
    (tmp_path / "01_client_files").mkdir()
    (tmp_path / "01_client_files" / ".DS_Store").write_text("")
    assert paths.state() == "empty"
    (tmp_path / "01_client_files" / "Client_volumes.xlsx").write_text("x")
    assert paths.state() == "client_files"
    (tmp_path / "03_consolidated").mkdir()
    (tmp_path / "03_consolidated" / "consolidated.xlsx").write_text("x")
    assert paths.state() == "ready"


def test_demo_data_never_generated_over_client_files(tmp_path):
    check_safe_target(tmp_path)                       # empty folder: fine
    (tmp_path / "01_client_files").mkdir()
    (tmp_path / "01_client_files" / "01_Bottling_volumes_FY25.xlsx").write_text("x")
    check_safe_target(tmp_path)                       # demo file names only: fine
    (tmp_path / "01_client_files" / "Client_volumes.xlsx").write_text("x")
    with pytest.raises(ClientDataPresent, match="Client_volumes.xlsx"):
        check_safe_target(tmp_path)


def test_api_uses_the_given_data_folder(tmp_path):
    shutil.copytree(paths.ROOT / "config", tmp_path / "config")
    data = tmp_path / "OneDrive" / "footprint data"
    c = TestClient(create_app(tmp_path, data_dir=data))
    ov = c.get("/api/overview").json()
    assert ov["data_dir"] == str(data) and ov["data_dir_source"] == "argument" and ov["data_lock"] is None
    assert c.get("/api/project/files").json()["raw_dir_abs"] == str(data / "01_client_files")


# ---------------------------------------------------------------- lock
def _write_lock(path: Path, host: str, pid: int, started: datetime):
    path.write_text(json.dumps(dict(host=host, user="someone", pid=pid, started_at=started.isoformat(), job="opti")),
                    encoding="utf-8")


def test_lock_acquire_release(tmp_path):
    p = tmp_path / locks.LOCK_NAME
    info = locks.acquire(p, "pipeline")
    assert {"host", "user", "pid", "started_at", "job"} <= set(info) and p.exists()
    assert locks.read(p)["mine"] and not locks.read(p)["stale"]
    locks.acquire(p, "again")                         # this process may take it again
    assert locks.release(p) and not p.exists()
    assert not locks.release(p)


def test_fresh_lock_of_another_computer_refused_stale_taken_over(tmp_path):
    p = tmp_path / locks.LOCK_NAME
    _write_lock(p, "other-laptop", 4242, datetime.now() - timedelta(minutes=10))
    with pytest.raises(locks.LockError, match="other-laptop"):
        locks.acquire(p, "optimise")
    assert not locks.release(p)                       # never removes someone else's lock without force
    _write_lock(p, "other-laptop", 4242, datetime.now() - timedelta(hours=locks.STALE_HOURS + 1))
    assert locks.read(p)["stale"]
    locks.acquire(p, "optimise")
    assert locks.read(p)["host"] == socket.gethostname()
    assert locks.release(p, force=True)


def test_lock_of_a_dead_process_on_this_computer_is_stale(tmp_path):
    p = tmp_path / locks.LOCK_NAME
    _write_lock(p, socket.gethostname(), 2 ** 22 + 12345, datetime.now())    # no such pid
    assert locks.read(p)["stale"]
    p.write_text("not json", encoding="utf-8")
    assert locks.read(p)["stale"]


def test_job_refused_while_another_computer_holds_the_lock(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    _write_lock(data / locks.LOCK_NAME, "other-laptop", 4242, datetime.now())
    jm = JobManager(tmp_path, data)
    with pytest.raises(RuntimeError, match="in use"):
        jm.start("report")
    assert not jm.jobs
    c = TestClient(create_app(tmp_path, data_dir=data))
    r = c.post("/api/jobs", json={"kind": "pipeline"})
    assert r.status_code == 409 and "other-laptop" in r.json()["detail"]
    assert c.get("/api/overview").json()["data_lock"]["host"] == "other-laptop"


def test_job_takes_and_releases_the_lock_and_passes_the_data_folder(tmp_path, monkeypatch):
    data = tmp_path / "data"
    seen = {}

    class FakeProc:
        def __init__(self, args, env=None, **_):
            seen.update(env=env, lock=(data / locks.LOCK_NAME).exists())
            self.stdout = iter(["ok\n"])

        def wait(self):
            return 0

    monkeypatch.setattr("backend.api.jobs.subprocess.Popen", FakeProc)
    jm = JobManager(tmp_path, data)
    job = jm.start("report")
    for _ in range(500):
        if job.status in ("done", "failed"):
            break
        time.sleep(0.01)
    assert job.status == "done" and seen["lock"] and seen["env"][paths.ENV_VAR] == str(data)
    assert not (data / locks.LOCK_NAME).exists()
    assert os.environ.get(paths.ENV_VAR) != str(data)   # the API process itself is not changed


def test_layout_created_with_readme_and_old_flat_layout_moved(tmp_path):
    (tmp_path / "raw").mkdir()
    (tmp_path / "raw" / "a.xlsx").write_text("x")
    (tmp_path / "scenarios" / "opti-1").mkdir(parents=True)
    (tmp_path / "notifications.jsonl").write_text("{}\n")
    paths.ensure_layout(tmp_path)
    assert (tmp_path / "01_client_files" / "a.xlsx").exists() and not (tmp_path / "raw").exists()
    assert (tmp_path / "06_scenarios" / "opti-1").is_dir()
    assert (tmp_path / "_system" / "notifications.jsonl").exists()
    assert all((tmp_path / p).is_dir() for p in paths.LAYOUT.values())
    assert "01_client_files" in (tmp_path / "README.md").read_text(encoding="utf-8")
    assert paths.data_path("data/raw/a.xlsx", tmp_path, data=tmp_path) == tmp_path / "01_client_files" / "a.xlsx"
    assert paths.migrate_layout(tmp_path) == []          # idempotent
