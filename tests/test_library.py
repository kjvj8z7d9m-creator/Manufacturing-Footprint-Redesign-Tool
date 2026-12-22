"""Scenario library (step 3): runs are kept side by side, never overwritten; comparison workbook; runs API."""
from __future__ import annotations

import json
import shutil
from datetime import datetime
from pathlib import Path

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from backend.api.app import create_app
from backend.api.jobs import commands
from backend.optimization import library
from backend.reporting.compare import comparison_tables, write_comparison
from tests._truth import DATA, ROOT


def fake_run(root: Path, run_id: str, scenario: str, created: str, savings: float, fingerprint: str = "fp1",
             parent: str | None = None, legacy: bool = False) -> Path:
    d = root / run_id
    d.mkdir(parents=True)
    res = dict(scenario=scenario, scenario_label=scenario.title(), run_at=created[:16].replace("T", " "),
               stamp="VALIDATED DATA (READINESS = YES)",
               summary=[dict(item="Annual savings (EUR)", value=savings, note=""),
                        dict(item="Sites closed", value="BTL_001", note="")],
               savings_by_lever=[dict(lever="site_fixed", label="Site fixed costs", baseline_eur=100.0,
                                      scenario_eur=100.0 - savings, savings_eur=savings)],
               sites=[dict(site_id="BTL_001", name="Arventis A", volume_before=10.0, status="closed", volume_after=0.0)])
    (d / "results.json").write_text(json.dumps(res), encoding="utf-8")
    (d / "results.xlsx").write_bytes(b"xlsx")
    if not legacy:
        library.write_meta(d, dict(run_id=run_id, scenario=scenario, label=scenario.title(), created_at=created,
                                   parent_run_id=parent, data_fingerprint=fingerprint, archived=False))
    return d


@pytest.fixture()
def root(tmp_path):
    r = tmp_path / "scenarios"
    fake_run(r, "opti-20261221-100000", "opti", "2026-12-21T10:00:00", 10.0)
    fake_run(r, "opti-20261222-090000", "opti", "2026-12-22T09:00:00", 12.0, fingerprint="fp2",
             parent="opti-20261221-100000")
    fake_run(r, "bold", "bold", "2026-12-20T08:00:00", 20.0, legacy=True)      # folder written before the library
    return r


def test_run_ids_are_unique_and_safe(tmp_path):
    t = datetime(2026, 12, 22, 1, 30, 0)
    a = library.new_run_id(tmp_path, "opti", t)
    assert a == "opti-20261222-013000"
    (tmp_path / a).mkdir()
    assert library.new_run_id(tmp_path, "opti", t) == "opti-20261222-013000-2"
    assert library.new_run_id(tmp_path, "my scenario/../x", t).startswith("my-scenario-x-")
    assert not library.valid_id("../config") and not library.valid_id("a/b") and library.valid_id("opti-1")


def test_runs_are_listed_newest_first_and_never_overwritten(root):
    runs = library.list_runs(root)
    assert [m["run_id"] for m in runs] == ["opti-20261222-090000", "opti-20261221-100000", "bold"]
    assert runs[2]["legacy"] and runs[2]["scenario"] == "bold"
    latest = library.latest_runs(root)
    assert latest["opti"]["run_id"] == "opti-20261222-090000" and latest["bold"]["run_id"] == "bold"
    assert library.resolve(root, "opti") == root / "opti-20261222-090000"            # scenario name → newest run
    assert library.resolve(root, "opti-20261221-100000") == root / "opti-20261221-100000"
    assert library.resolve(root, "../x") is None and library.resolve(root, "nothing") is None


def test_archive_and_edit_only_editable_fields(root):
    m = library.update_meta(root, "opti-20261222-090000", {"archived": True, "note": "superseded"})
    assert m["archived"] and m["note"] == "superseded"
    assert library.latest_runs(root)["opti"]["run_id"] == "opti-20261221-100000"   # archived runs step aside
    assert [r["run_id"] for r in library.list_runs(root, include_archived=False)] == ["opti-20261221-100000", "bold"]
    with pytest.raises(ValueError):
        library.update_meta(root, "opti-20261221-100000", {"data_fingerprint": "forged"})
    with pytest.raises(KeyError):
        library.update_meta(root, "missing", {"note": "x"})


def test_approved_baseline_found_by_fingerprint(tmp_path):
    b = tmp_path / "baselines"
    for i, (fp, at) in enumerate([("fp1", "2026-12-20T10:00:00"), ("fp1", "2026-12-21T10:00:00"), ("fp2", "x")]):
        (b / f"b{i}").mkdir(parents=True)
        (b / f"b{i}" / "meta.json").write_text(json.dumps(dict(id=f"b{i}", name=f"B{i}", data_fingerprint=fp,
                                                                approved_at=at)), encoding="utf-8")
    assert library.approved_baseline(b, "fp1")["id"] == "b1"
    assert library.approved_baseline(b, "none") is None


def test_comparison_workbook(root, tmp_path):
    t = comparison_tables(root, ["opti-20261221-100000", "opti-20261222-090000", "bold"], current_fingerprint="fp2")
    assert list(t) == ["INDEX", "SUMMARY", "SAVINGS", "SITES"]
    assert t["INDEX"].stale.tolist() == [True, False, None]                           # legacy run: unknown
    s = t["SUMMARY"].set_index("item")
    assert s.loc["Annual savings (EUR)"].tolist() == [10.0, 12.0, 20.0]
    assert t["SAVINGS"]["bold savings_eur"].tolist() == [20.0]
    out = write_comparison(tmp_path / "cmp.xlsx", t)
    assert set(pd.ExcelFile(out).sheet_names) == {"INDEX", "SUMMARY", "SAVINGS", "SITES"}
    with pytest.raises(KeyError):
        comparison_tables(root, ["unknown-run"])


def test_rerun_job_needs_one_scenario():
    assert commands("optimise", "opti", parent="opti-20261221-100000") == [
        ["backend.optimization.run", "--scenario", "opti", "--parent", "opti-20261221-100000"]]
    with pytest.raises(ValueError):
        commands("optimise", "all", parent="opti-20261221-100000")


@pytest.fixture()
def api(root, tmp_path):
    app_root = tmp_path / "app"
    shutil.copytree(ROOT / "config", app_root / "config")
    shutil.copytree(root, app_root / "data" / "06_scenarios")
    if (DATA / "03_consolidated").exists():
        shutil.copytree(DATA / "03_consolidated", app_root / "data" / "03_consolidated")
    return app_root, TestClient(create_app(app_root, data_dir=app_root / "data"))


def test_runs_api(api):
    _, c = api
    runs = c.get("/api/runs").json()
    assert [r["run_id"] for r in runs] == ["opti-20261222-090000", "opti-20261221-100000", "bold"]
    assert runs[0]["parent_run_id"] == "opti-20261221-100000" and runs[0]["name"] == "opti"
    cards = {s["name"]: s["run_id"] for s in c.get("/api/scenarios").json()}
    assert cards == {"opti": "opti-20261222-090000", "bold": "bold"}
    assert c.get("/api/scenarios/opti-20261221-100000").json()["summary"][0]["value"] == 10.0
    r = c.patch("/api/runs/opti-20261222-090000", json={"archived": True})
    assert r.status_code == 200 and r.json()["archived"] is True
    assert {s["name"]: s["run_id"] for s in c.get("/api/scenarios").json()}["opti"] == "opti-20261221-100000"
    assert c.patch("/api/runs/opti-20261222-090000", json={}).status_code == 422
    assert c.patch("/api/runs/nope", json={"note": "x"}).status_code == 404
    assert c.get("/api/runs/bold/results.xlsx").status_code == 200
    assert c.get("/api/runs/bold/results.xlsx?variant=../../config").status_code == 404
    cmp = c.get("/api/runs/compare.xlsx?ids=opti-20261221-100000,bold")
    assert cmp.status_code == 200 and cmp.content[:2] == b"PK"
    assert c.get("/api/runs/compare.xlsx?ids=missing").status_code == 404


def test_run_setup_and_job_settings(api):
    _, c = api
    s = c.get("/api/run-setup").json()
    assert {p["name"] for p in s["presets"]} >= {"now", "opti", "bold"}
    assert [o["name"] for o in s["objectives"]] == ["net_of_one_offs", "recurring_only"]
    assert {layer["name"]: layer["supported"] for layer in s["layers"]} == {"distillery": False, "bottling": True, "dc": True}
    cmd = commands("optimise", "opti", settings={"optimise_dc": True, "objective": "recurring_only"})
    assert cmd == [["backend.optimization.run", "--scenario", "opti", "--settings",
                    '{"objective": "recurring_only", "optimise_dc": true}']]
    with pytest.raises(ValueError):
        commands("optimise", "opti", settings={"rm": "-rf"})
