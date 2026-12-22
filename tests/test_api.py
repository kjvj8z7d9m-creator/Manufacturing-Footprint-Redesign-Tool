"""P5 tests: the dashboard API reads the pipeline outputs and writes only decisions and the register.

The API runs on a temporary copy of config/ and data/ so the tests never touch the repo's files.
"""
from __future__ import annotations

import shutil

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from backend.api import register
from backend.api.app import create_app
from backend.api.jobs import commands
from backend.paths import sub
from tests._truth import DATA, ROOT


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    root = tmp_path_factory.mktemp("api_root")
    shutil.copytree(ROOT / "config", root / "config")
    for d in ("consolidated", "model", "scenarios"):
        if sub(DATA, d).exists():
            shutil.copytree(sub(DATA, d), sub(root / "data", d))
    return root, TestClient(create_app(root, data_dir=root / "data"))


def test_overview_and_pages_load(env):
    _, c = env
    ov = c.get("/api/overview").json()
    assert {"quality_status", "ready", "readiness", "scenarios"} <= set(ov)
    for path in ("/api/data/tables", "/api/quality", "/api/quality/validation-log", "/api/assumptions",
                 "/api/constraints", "/api/scenarios"):
        assert c.get(path).status_code == 200, path


def test_data_table_paging_search_and_lineage(env):
    _, c = env
    t = c.get("/api/data/tables/sites?limit=5").json()
    assert t["total"] > 5 and len(t["rows"]) == 5 and t["key"] == ["site_id"]
    assert c.get("/api/data/tables/sites?q=Angouleme").json()["total"] == 1
    lin = c.get("/api/data/lineage?table=sites&key=BTL_010").json()
    assert lin and {"field", "source_type", "ref"} <= set(lin[0])
    assert c.get("/api/data/tables/nope").status_code == 404


def test_decision_saved_to_the_decisions_file(env):
    root, c = env
    item = c.get("/api/quality/validation-log").json()[0]["item_id"]
    r = c.put(f"/api/quality/validation-log/{item}", json={"status": "validated", "decision": "ok", "validated_by": "Consultant A"})
    assert r.status_code == 200
    d = pd.read_csv(root / "config" / "validation_decisions.csv", dtype=str, keep_default_na=False)
    assert d.set_index("item_id").at[item, "status"] == "validated"
    shown = {x["item_id"]: x for x in c.get("/api/quality/validation-log").json()}
    assert shown[item]["status"] == "validated" and shown[item]["validated_by"] == "Consultant A"
    assert c.put(f"/api/quality/validation-log/{item}", json={"status": "maybe"}).status_code == 422
    assert c.put("/api/quality/validation-log/V-unknown", json={"status": "validated"}).status_code == 404


def test_constraint_edit_keeps_comments_and_refuses_invalid(env):
    root, c = env
    path = root / "config" / "constraints.yaml"
    r = c.put("/api/constraints/C012", json={"status": "rejected", "author": "Consultant A"})
    assert r.status_code == 200 and r.json()["status"] == "rejected" and "Consultant A" in r.json()["last_change"]
    text = path.read_text(encoding="utf-8")
    assert "# Constraint register" in text and "# ---------------------------------------------------------------- rules of origin" in text
    before = text
    assert c.put("/api/constraints/C014", json={"value": 1.7}).status_code == 422      # not a share
    assert c.put("/api/constraints/C001", json={"status": "maybe"}).status_code == 422
    assert c.put("/api/constraints/C999", json={"status": "validated"}).status_code == 404
    assert path.read_text(encoding="utf-8") == before                                  # untouched
    from backend.model.constraints import load_register
    assert not load_register(path).errors


def test_new_constraint_is_always_proposed(env):
    root, c = env
    r = c.post("/api/constraints", json={"type": "forbid_product_site", "description": "test",
                                         "scope": {"product_id": "PRD_0001", "site_id": "BTL_001"}})
    assert r.status_code == 201
    new = r.json()
    assert new["status"] == "proposed" and new["id"].startswith("C")
    assert any(x["id"] == new["id"] and x["status"] == "proposed" for x in register.read(root / "config" / "constraints.yaml"))
    assert c.post("/api/constraints", json={"type": "teleport"}).status_code == 422
    assert c.post("/api/constraints", json={"type": "min_site_volume", "scope": {"country": "FR"},
                                            "min_share": 2}).status_code == 422


def test_scenarios_and_variants(env):
    root, c = env
    lst = c.get("/api/scenarios").json()
    if not lst:
        pytest.skip("no scenario computed in data/scenarios")
    s = lst[0]
    assert s["variants"][0] == "best"
    res = c.get(f"/api/scenarios/{s['name']}").json()
    assert {"summary", "savings_by_lever", "sites", "flows", "allocation"} <= set(res)
    for v in s["variants"][1:]:
        assert c.get(f"/api/scenarios/{s['name']}?variant={v}").status_code == 200
    assert c.get(f"/api/scenarios/{s['name']}?variant=../../../config").status_code == 404


def test_job_commands_are_the_terminal_commands():
    assert commands("pipeline") == [["backend.ingestion.run"], ["backend.quality.run"], ["backend.model.run"]]
    assert commands("optimise", "opti") == [["backend.optimization.run", "--scenario", "opti"]]
    assert commands("optimise", "all", True) == [["backend.optimization.run", "--all", "--allow-not-ready"]]
    with pytest.raises(ValueError):
        commands("format_disk")


def test_bad_job_kind_refused(env):
    _, c = env
    assert c.post("/api/jobs", json={"kind": "format_disk"}).status_code == 422


def test_home_page_served_with_or_without_built_dashboard(env, tmp_path):
    root, c = env
    r = c.get("/")
    assert r.status_code == 200 and "text/html" in r.headers["content-type"]
    assert "not built" in r.text            # the temporary root has no frontend/dist
    assert (ROOT / "frontend" / "dist" / "index.html").exists(), "the built dashboard must be shipped in the repo"
    full = TestClient(create_app(ROOT))
    home = full.get("/")
    assert home.status_code == 200 and '<div id="root">' in home.text
    asset = next((ROOT / "frontend" / "dist" / "assets").glob("*.js")).name
    assert full.get(f"/assets/{asset}").status_code == 200


def test_sensitivity_and_reports_endpoints(env):
    root, c = env
    lst = c.get("/api/scenarios").json()
    if lst:
        r = c.get(f"/api/scenarios/{lst[0]['name']}/sensitivity")
        assert r.status_code in (200, 404)
    assert c.get("/api/reports").status_code == 200
    assert c.get("/api/reports/../../config/constraints.yaml").status_code == 404
    assert commands("sensitivity", "bold") == [["backend.optimization.sensitivity", "--scenario", "bold"]]
    assert commands("report") == [["backend.reporting.deck"]]
