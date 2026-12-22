"""Steps 6–7 API: templates, client files upload, deliveries, manual corrections, Baseline page and approval.

Runs on a temporary copy of config/ and data/ (the repo's files are never touched).
"""
from __future__ import annotations

import io
import json
import shutil

import pytest
from fastapi.testclient import TestClient

from backend.api.app import create_app
from backend.model.network import sankey
from backend.paths import sub
from tests._truth import DATA, ROOT

XLSX = b"PK\x03\x04" + b"0" * 100


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    if not (DATA / "01_client_files" / "08_Client_answers_round2.xlsx").exists():   # wiped by the round-1 tests
        from demo_data_generator.client_answers import generate
        generate()
    root = tmp_path_factory.mktemp("project_api")
    shutil.copytree(ROOT / "config", root / "config")
    for d in ("consolidated", "model", "raw", "templates"):
        if sub(DATA, d).exists():
            shutil.copytree(sub(DATA, d), sub(root / "data", d))
    return root, TestClient(create_app(root, data_dir=root / "data"))


# ---------------------------------------------------------------- templates
def test_blank_template_generated_listed_and_downloaded(env):
    root, c = env
    r = c.post("/api/project/templates/blank")
    assert r.status_code == 201 and r.json()["name"] == "Data_collection_template_blank.xlsx"
    lst = {t["name"]: t for t in c.get("/api/project/templates").json()}
    assert "Data_collection_template_blank.xlsx" in lst
    assert lst["Data_collection_template_partial.xlsx"]["used_by_mapping"] is True
    d = c.get("/api/project/templates/Data_collection_template_blank.xlsx")
    assert d.status_code == 200 and d.content[:4] == b"PK\x03\x04"
    for bad in ("../../config/mapping.yaml", "..%2F..%2Fconfig%2Fmapping.yaml", "nope.xlsx"):
        assert c.get(f"/api/project/templates/{bad}").status_code == 404


# ---------------------------------------------------------------- client files
def test_raw_files_show_which_mapping_source_they_feed(env):
    _, c = env
    js = c.get("/api/project/files").json()
    files = {f["name"]: f for f in js["files"]}
    assert {s["id"] for s in files["06_Logistics_costs.xlsx"]["sources"]} == {"raw_transport_rates", "raw_lanes"}
    r2 = files["08_Client_answers_round2.xlsx"]
    assert r2["used_by_mapping"] and all(s["delivery"] == "round2" for s in r2["sources"])
    assert js["max_upload_mb"] == 50


def test_upload_sanitises_names_limits_types_and_never_overwrites_silently(env):
    root, c = env
    up = lambda name, body=XLSX, **kw: c.post("/api/project/files", files=[("files", (name, io.BytesIO(body)))], **kw)
    r = up("09_New_client_file.xlsx")
    assert r.status_code == 201 and (root / "data" / "01_client_files" / "09_New_client_file.xlsx").read_bytes() == XLSX
    f = {x["name"]: x for x in c.get("/api/project/files").json()["files"]}["09_New_client_file.xlsx"]
    assert f["used_by_mapping"] is False and f["sources"] == []
    # existing file: refused unless overwrite is explicit
    assert up("09_New_client_file.xlsx", XLSX + b"1").status_code == 409
    assert (root / "data" / "01_client_files" / "09_New_client_file.xlsx").read_bytes() == XLSX
    r = up("09_New_client_file.xlsx", XLSX + b"1", data={"overwrite": "true"})
    assert r.status_code == 201 and r.json()["overwritten"] == ["09_New_client_file.xlsx"]
    # names and types
    for bad in ("../evil.xlsx", "..\\evil.xlsx", "sub/evil.xlsx", ".hidden.xlsx", "macro.xlsm", "run.sh", "a..b.csv"):
        assert up(bad).status_code == 422, bad
    assert up("fake.xlsx", b"not a zip").status_code == 422
    assert up("binary.csv", b"a;b\x00c").status_code == 422
    assert up("ok.csv", b"Country;Volume\nFR;1\n").status_code == 201
    assert not list((root / "data" / "01_client_files").glob(".upload-*"))
    assert not (root / "data" / "evil.xlsx").exists() and not (root / "evil.xlsx").exists()


def test_upload_size_limit(env, monkeypatch):
    root, c = env
    from backend.api import routes_project
    monkeypatch.setattr(routes_project, "MAX_UPLOAD_BYTES", 1024)
    r = c.post("/api/project/files", files=[("files", ("big.csv", io.BytesIO(b"x" * 5000)))])
    assert r.status_code == 413 and not (root / "data" / "01_client_files" / "big.csv").exists()


# ---------------------------------------------------------------- deliveries
def test_deliveries_toggle_persisted_in_project_yaml(env):
    root, c = env
    d = c.get("/api/project/deliveries").json()
    assert [x["name"] for x in d["deliveries"]] == ["round2"] and d["excluded_deliveries"] == []
    r = c.put("/api/project/deliveries", json={"excluded_deliveries": ["round2"]})
    assert r.status_code == 200 and r.json()["deliveries"][0]["excluded"] is True
    text = (root / "config" / "project.yaml").read_text(encoding="utf-8")
    assert "round2" in text and "# Project settings" in text
    f = {x["name"]: x for x in c.get("/api/project/files").json()["files"]}
    assert f["08_Client_answers_round2.xlsx"]["excluded"] is True
    assert c.put("/api/project/deliveries", json={"excluded_deliveries": ["round9"]}).status_code == 422
    assert c.put("/api/project/deliveries", json={"excluded_deliveries": []}).json()["excluded_deliveries"] == []


# ---------------------------------------------------------------- corrections
def test_correction_saved_with_provenance_and_checked(env):
    root, c = env
    ok = dict(table="sites", key="BTL_001", field="fixed_cost_eur", value="15000000", author="Consultant A",
              reason="Confirmed by the plant controller")
    r = c.post("/api/data/corrections", json=ok)
    assert r.status_code == 201 and r.json()["timestamp"]
    lst = c.get("/api/data/corrections").json()
    assert lst[0]["status"] == "pending" and lst[0]["author"] == "Consultant A"
    text = (root / "config" / "manual_corrections.csv").read_text(encoding="utf-8")
    assert "Confirmed by the plant controller" in text
    for bad in (dict(ok, key="BTL_999"), dict(ok, field="site_id"), dict(ok, value="abc"), dict(ok, table="x"),
                dict(ok, author=" "), dict(ok, reason="")):
        assert c.post("/api/data/corrections", json=bad).status_code == 422, bad
    assert len(c.get("/api/data/corrections").json()) == 1


# ---------------------------------------------------------------- baseline
def test_baseline_page_and_sankey_reconcile_with_model_review(env):
    root, c = env
    b = c.get("/api/baseline").json()
    rv = json.loads((root / "data" / "04_model_review" / "model_review.json").read_text(encoding="utf-8"))
    total = sum(s["volume_bottles"] for s in rv["baseline_by_site"])
    assert b["kpis"]["volume_bottles"] == pytest.approx(total)
    assert b["kpis"]["bottling_sites"] == len(rv["baseline_by_site"]) and b["kpis"]["lines"] > 0
    assert b["network"]["total_bottles"] == pytest.approx(total)
    assert all(n["lat"] is not None for n in b["network"]["nodes"] if n["site_type"] == "bottling")
    s = c.get("/api/baseline/sankey").json()
    bulk = sum(x["value"] for x in s["links"] if x["flow_type"] == "bulk")
    fin = sum(x["value"] for x in s["links"] if x["flow_type"] == "finished")
    assert bulk == pytest.approx(total, rel=1e-9) and fin == pytest.approx(total, rel=1e-9)
    reg = c.get("/api/baseline/sankey?dc_level=region").json()
    assert sum(x["value"] for x in reg["links"]) == pytest.approx(2 * total, rel=1e-9)
    assert len([n for n in reg["nodes"] if n["layer"] == "dc"]) < len([n for n in s["nodes"] if n["layer"] == "dc"])
    # filters: per category, the totals still add up to the baseline
    cats = {f["category"] for f in b["network"]["flows"]}
    per_cat = sum(sankey(b["network"], category=k, flow_type="bulk")["total_bottles"] for k in cats)
    assert per_cat == pytest.approx(total, rel=1e-9)
    site = b["by_site"][0]
    one = c.get(f"/api/baseline/sankey?site={site['site_id']}&flow_type=finished").json()
    assert sum(x["value"] for x in one["links"]) == pytest.approx(site["volume_bottles"], rel=1e-9)
    assert c.get("/api/baseline/sankey?flow_type=air").status_code == 422


def test_baseline_approval_snapshot(env):
    root, c = env
    assert c.get("/api/baseline").json()["approval"]["status"] == "never_approved"
    body = dict(name="Baseline FY25 v1", author="Consultant A",
                checklist=dict(data_validated_with_client=True, map_reviewed_with_client=True, comment="Steering 1"))
    assert c.post("/api/baseline/approve", json=dict(body, checklist=dict(data_validated_with_client=True))) \
        .status_code == 422
    assert c.post("/api/baseline/approve", json=dict(body, author="")).status_code == 422
    r = c.post("/api/baseline/approve", json=body)
    assert r.status_code == 201
    meta = r.json()
    for k in ("id", "name", "author", "approved_at", "provisional", "data_fingerprint", "checklist"):
        assert k in meta
    d = root / "data" / "05_baselines" / meta["id"]
    assert {p.name for p in d.iterdir()} >= {"meta.json", "consolidated.xlsx", "model_review.json"}
    stored = json.loads((d / "meta.json").read_text(encoding="utf-8"))
    rv = json.loads((root / "data" / "04_model_review" / "model_review.json").read_text(encoding="utf-8"))
    from backend.model.io import load_consolidated
    from backend.optimization.run import data_fingerprint
    assert stored["data_fingerprint"] == data_fingerprint(load_consolidated(d / "consolidated.xlsx"))
    assert stored["provisional"] is (not rv["ready"]) and stored["checklist"]["comment"] == "Steering 1"
    lst = c.get("/api/baselines").json()
    assert lst[0]["id"] == meta["id"] and lst[0]["matches_current_data"] is True
    assert c.get("/api/baseline").json()["approval"]["status"] == "approved"
    # a second approval in the same second gets its own folder
    assert c.post("/api/baseline/approve", json=body).json()["id"] != meta["id"]


def test_approval_refused_when_model_review_is_stale(env):
    root, c = env
    import os
    import time
    x = root / "data" / "03_consolidated" / "consolidated.xlsx"
    t = time.time() + 60
    os.utime(x, (t, t))
    body = dict(name="x", author="y", checklist=dict(data_validated_with_client=True, map_reviewed_with_client=True))
    assert c.post("/api/baseline/approve", json=body).status_code == 409
