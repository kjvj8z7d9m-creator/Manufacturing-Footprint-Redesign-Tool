import os
import time
from pathlib import Path

from backend.api import freshness
from backend.paths import data_path, sub


class P:
    def __init__(self, root: Path):
        self.root, self.data = root, root / "data"
        self.consolidated = sub(self.data, "consolidated") / "consolidated.xlsx"

    def resolve(self, rel):
        rel = str(rel)
        return data_path(rel, self.root, self.data)


def setup(tmp_path):
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "mapping.yaml").write_text(
        "paths: {raw: data/raw}\nsources:\n  - {id: s1, file: '{raw}/a.xlsx', table: sites, source_type: client_raw}\n")
    (tmp_path / "data" / "01_client_files").mkdir(parents=True)
    (tmp_path / "data" / "03_consolidated").mkdir()
    (tmp_path / "data" / "01_client_files" / "a.xlsx").write_text("x")
    old = time.time() - 3600
    os.utime(tmp_path / "data" / "01_client_files" / "a.xlsx", (old, old))
    os.utime(tmp_path / "config" / "mapping.yaml", (old, old))
    (tmp_path / "data" / "03_consolidated" / "consolidated.xlsx").write_text("x")
    return P(tmp_path)


def test_up_to_date_then_new_file_detected_and_settles(tmp_path):
    p = setup(tmp_path)
    assert freshness.state(p)["up_to_date"]
    time.sleep(1.1)
    new = tmp_path / "data" / "01_client_files" / "b.xlsx"
    new.write_text("y")
    future = time.time() + 2
    os.utime(new, (future, future))
    st = freshness.state(p)
    assert not st["up_to_date"] and [c["name"] for c in st["changed"]] == ["b.xlsx"]
    assert st["unmapped"] == ["b.xlsx"]
    assert not st["settled"]
    assert freshness.state(p, now=time.time() + freshness.SETTLE_S + 5)["settled"]


class FakeJobs:
    def __init__(self):
        self.started = []

    def running(self):
        return None

    def start(self, kind):
        self.started.append(kind)
        return type("J", (), {"id": f"j{len(self.started)}"})()


def test_auto_refresh_runs_pipeline_once_per_change(tmp_path, monkeypatch):
    monkeypatch.delenv("FOOTPRINT_AUTO_REFRESH", raising=False)
    p = setup(tmp_path)
    f = tmp_path / "data" / "01_client_files" / "a.xlsx"
    t = time.time() + 5
    os.utime(f, (t, t))
    jobs = FakeJobs()
    r = freshness.AutoRefresher(p, jobs)
    later = time.time() + freshness.SETTLE_S + 30
    assert r.tick(now=time.time()) is None          # not settled yet
    assert r.tick(now=later) == "j1"
    assert r.tick(now=later) is None                # same change: not retried
    assert jobs.started == ["pipeline"]


def test_auto_refresh_off(tmp_path, monkeypatch):
    p = setup(tmp_path)
    (tmp_path / "config" / "project.yaml").write_text("auto_refresh: false\n")
    monkeypatch.delenv("FOOTPRINT_AUTO_REFRESH", raising=False)
    assert not freshness.auto_refresh_enabled(tmp_path)
    monkeypatch.setenv("FOOTPRINT_AUTO_REFRESH", "0")
    (tmp_path / "config" / "project.yaml").write_text("auto_refresh: true\n")
    assert not freshness.auto_refresh_enabled(tmp_path)
    assert p
