"""Greenfield focus region (option): scoring maths, robustness, template round-trip, API, study from a run."""
from __future__ import annotations

import io
import json
import shutil
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from backend.api.app import create_app
from backend.location import focus_scoring as fs
from backend.location import greenfield_focus as gf
from backend.paths import sub
from demo_data_generator import greenfield_focus as demo

ROOT = Path(__file__).resolve().parents[1]

G = [fs.Group("a", "A", 60), fs.Group("b", "B", 40)]
C = [fs.Criterion("x", "X", "a", "u", "higher_is_better", 1),
     fs.Criterion("y", "Y", "a", "u", "lower_is_better", 3),
     fs.Criterion("z", "Z", "b", "u", "higher_is_better", 5, "thresholds", ((0, 0), (5, 50), (10, 100)))]


def _vals(rows: dict) -> pd.DataFrame:
    return pd.DataFrame(rows, index=["c1", "c2", "c3"][: len(next(iter(rows.values())))]).reindex(columns=["x", "y", "z"])


def test_default_config_parses_with_the_four_groups():
    groups, crits = gf.criteria(gf.load_config())
    assert [g.id for g in groups] == ["labour", "logistics", "utilities_esg", "risks_incentives"]
    assert len(crits) >= 16 and all(c.definition for c in crits)
    assert fs.effective_weights(groups, crits).sum() == pytest.approx(1.0)


def test_weights_normalised_by_group_and_criterion():
    w = fs.effective_weights(G, C)
    assert w.sum() == pytest.approx(1.0)
    assert w["x"] == pytest.approx(0.6 * 0.25) and w["y"] == pytest.approx(0.6 * 0.75) and w["z"] == pytest.approx(0.4)
    w2 = fs.effective_weights(G, C, {"a": 1, "b": 1}, {"x": 0})
    assert w2["x"] == 0 and w2["y"] == pytest.approx(0.5) and w2.sum() == pytest.approx(1.0)
    # a group whose criteria are all at 0 drops out; the others still sum to 100 %
    w3 = fs.effective_weights(G, C, None, {"z": 0})
    assert w3["z"] == 0 and w3.sum() == pytest.approx(1.0)


def test_minmax_direction_thresholds_and_no_spread():
    v = _vals(dict(x=[10, 20, 30], y=[1, 2, 3], z=[4, 5, 12]))
    s = fs.criterion_scores(v, C, no_spread_score=50)
    assert list(s.x) == [0, 50, 100]          # higher is better
    assert list(s.y) == [100, 50, 0]          # lower is better
    assert list(s.z) == [0, 50, 100]          # thresholds (step scale)
    flat = fs.criterion_scores(_vals(dict(x=[7, 7, 7], y=[1, 2, 3], z=[0, 0, 0])), C, no_spread_score=50)
    assert list(flat.x) == [50, 50, 50]


def test_missing_values_are_not_filled_and_coverage_shown():
    v = _vals(dict(x=[10, 20, 30], y=[1, np.nan, 3], z=[0, 10, np.nan]))
    sc = fs.score(v, G, C)
    c = sc.candidates.set_index("candidate_id")
    w = fs.effective_weights(G, C)
    assert c.at["c2", "coverage"] == pytest.approx(1 - w["y"])
    assert c.at["c3", "coverage"] == pytest.approx(1 - w["z"])
    # total = weighted mean over the criteria WITH a value (renormalised), contributions add up to it
    s2 = (w["x"] * 50 + w["z"] * 100) / (w["x"] + w["z"])
    assert c.at["c2", "total_score"] == pytest.approx(s2)
    assert c.at["c2", "contrib_a"] + c.at["c2", "contrib_b"] == pytest.approx(s2)
    assert set(zip(sc.missing.candidate_id, sc.missing.criterion_id, strict=True)) == {("c2", "y"), ("c3", "z")}
    assert sc.scores.isna().sum().sum() == 2       # nothing filled
    assert sorted(c["rank"]) == [1, 2, 3]


def test_robustness_deterministic_with_seed_and_dominant_candidate():
    v = _vals(dict(x=[30, 10, 20], y=[1, 3, 2], z=[12, 0, 5]))   # c1 dominates every criterion
    r1 = fs.robustness(v, G, C, draws=200, perturbation=0.3, seed=7)
    r2 = fs.robustness(v, G, C, draws=200, perturbation=0.3, seed=7)
    pd.testing.assert_frame_equal(r1["draws"], r2["draws"])
    d = r1["draws"].set_index("candidate_id")
    assert d.at["c1", "share_first"] == 1.0 and d.at["c1", "rank_max"] == 1
    assert d.share_first.sum() == pytest.approx(1.0)
    assert r1["flips"].flip_share.isna().all()      # a dominant candidate never loses


def test_winner_flip_threshold():
    # c1 best on x, c2 best on z: shifting weight to group b makes c2 win
    v = _vals(dict(x=[30, 10], y=[1, 1], z=[0, 12]))
    sc = fs.score(v, G, C, {"a": 80, "b": 20})
    assert sc.candidates.iloc[0].candidate_id == "c1"
    f = fs.robustness(v, G, C, {"a": 80, "b": 20}, draws=50)["flips"].set_index("id")
    assert f.at["b", "new_winner"] == "c2" and 0.2 < f.at["b", "flip_share"] <= 0.6


def test_demo_study_and_template_round_trip(tmp_path):
    d = demo.generate(tmp_path)
    cfg = gf.load_config()
    st = gf.StudyStore(tmp_path, cfg)
    s = st.get(demo.STUDY_ID)
    vals = st.values(demo.STUDY_ID)
    assert len(s["candidates"]) == 5 and all("FICTIONAL" in v["source"] for v in vals)
    assert len(vals) == 5 * len(st.crits) - len(demo.MISSING)
    res = json.loads((d / "results.json").read_text())
    assert len(res["missing"]) == len(demo.MISSING) and len(res["scorecard"]) == 5
    # round trip: template pre-filled with the values → re-import changes nothing
    content = gf.write_template(s, vals, st.crits, st.groups)
    wb = load_workbook(io.BytesIO(content))
    assert {"values", "criteria"} <= set(wb.sheetnames)
    rep = gf.import_template(st, demo.STUDY_ID, content)
    assert rep["candidates_added"] == 0 and rep["values"] == len(vals)
    after = {(v["candidate_id"], v["criterion_id"]): v["value"] for v in st.values(demo.STUDY_ID)}
    assert after == {(v["candidate_id"], v["criterion_id"]): v["value"] for v in vals}
    # a new row without candidate_id becomes a candidate; a bad value stays missing (warning)
    ws = wb["values"]
    head = [c.value for c in ws[1]]
    r = ws.max_row + 1
    for k, v in dict(name="New zone", country="PL", region="Europe East", lat=50.0, lon=19.9,
                     port_distance=400, motorway_distance="n/a").items():
        ws.cell(r, head.index(k) + 1, v)
    buf = io.BytesIO()
    wb.save(buf)
    rep = gf.import_template(st, demo.STUDY_ID, buf.getvalue())
    assert rep["candidates_added"] == 1 and any(f["severity"] == "warning" for f in rep["findings"])
    s2 = st.get(demo.STUDY_ID)
    new = [c for c in s2["candidates"] if c["name"] == "New zone"][0]
    assert new["candidate_id"] == "CAND_06" and new["origin"] == "import"
    nv = [v for v in st.values(demo.STUDY_ID) if v["candidate_id"] == "CAND_06"]
    assert [v["criterion_id"] for v in nv] == ["port_distance"]


def test_candidate_checks(tmp_path):
    st = gf.StudyStore(tmp_path, gf.load_config())
    with pytest.raises(gf.StudyError):
        st.create("x", "Europe East", [dict(name="A", country="ZZ", lat=1, lon=1)])
    with pytest.raises(gf.StudyError):
        st.create("x", "Europe East", [dict(name="A", country="PL", lat=100, lon=1)])
    with pytest.raises(gf.StudyError):
        st.create("x", "", [])
    with pytest.raises(KeyError):
        st.get("../config")


def _fixture_run(scen: Path) -> str:
    """A minimal scenario-library run folder with a GREENFIELD table (no optimisation needed)."""
    rid = "opti-20261222-120000"
    d = scen / rid
    d.mkdir(parents=True)
    gfr = [dict(site_id="GF_LOC_PL", location_id="LOC_PL", name="Greenfield Lodz", city="Lodz", country="PL",
                region="Europe East", lat=51.76, lon=19.46, opened=1, modules_built=2, volume_after=2.5e7),
           dict(site_id="GF_LOC_MX", location_id="LOC_MX", name="Greenfield Guadalajara", city="Guadalajara",
                country="MX", region="Latin America", lat=20.67, lon=-103.35, opened=0, modules_built=0, volume_after=0),
           dict(item="greenfield candidate", location_id="LOC_XX", reason="benchmark logistics rate missing")]
    (d / "results.json").write_text(json.dumps(dict(summary=[], greenfield=gfr, run_at="2026-12-22 12:00")))
    (d / "meta.json").write_text(json.dumps(dict(run_id=rid, scenario="opti", label="Optimised + greenfield",
                                                 created_at="2026-12-22T12:00:00")))
    return rid


def test_api_create_from_run_compute_and_export(tmp_path):
    root = tmp_path / "root"
    shutil.copytree(ROOT / "config", root / "config")
    data = root / "data"
    rid = _fixture_run(sub(data, "scenarios"))
    c = TestClient(create_app(root, data_dir=data))
    cfg = c.get("/api/greenfield-focus/config").json()
    assert len(cfg["groups"]) == 4 and cfg["criteria"][0]["definition"]
    runs = c.get("/api/greenfield-focus/runs").json()
    assert [r["run_id"] for r in runs] == [rid] and [o["site_id"] for o in runs[0]["opened"]] == ["GF_LOC_PL"]
    assert c.get("/api/greenfield-focus/studies").json() == []

    r = c.post("/api/greenfield-focus/studies", json=dict(
        label="Poland focus", from_run=rid,
        candidates=[dict(name="Wroclaw", country="PL", lat=51.11, lon=17.03)]))
    assert r.status_code == 201, r.text
    out = r.json()
    sid = out["study"]["study_id"]
    cands = out["study"]["candidates"]
    assert out["study"]["region"] == "Europe East" and out["study"]["source_run_id"] == rid
    assert [(x["name"], x["origin"]) for x in cands] == [("Lodz", "run"), ("Wroclaw", "manual")]
    assert (sub(data, "greenfield_focus") / sid / "study.json").exists()
    # no value yet: everything is to collect, no score
    assert len(out["result"]["missing"]) == 2 * len(cfg["criteria"])
    assert all(x["total_score"] is None for x in out["result"]["scorecard"])

    vals = [dict(candidate_id="CAND_01", criterion_id="port_distance", value=300),
            dict(candidate_id="CAND_02", criterion_id="port_distance", value=500),
            dict(candidate_id="CAND_02", criterion_id="skilled_operators", value="12", source="statistics office")]
    out = c.patch(f"/api/greenfield-focus/studies/{sid}/values", json=vals).json()
    sc = {x["candidate_id"]: x for x in out["result"]["scorecard"]}
    assert sc["CAND_01"]["coverage"] < sc["CAND_02"]["coverage"]
    src = {v["criterion_id"]: v["source"] for v in out["values"] if v["candidate_id"] == "CAND_02"}
    assert src == {"port_distance": "manual entry (dashboard)", "skilled_operators": "statistics office"}
    assert c.patch(f"/api/greenfield-focus/studies/{sid}/values",
                   json=[dict(candidate_id="CAND_09", criterion_id="port_distance", value=1)]).status_code == 422

    # live compute does not save; PUT weights saves
    live = c.post(f"/api/greenfield-focus/studies/{sid}/compute", json=dict(weights=dict(groups={"logistics": 100}))).json()
    assert live["result"]["weights"]["groups"]["logistics"] == 100
    assert c.get(f"/api/greenfield-focus/studies/{sid}").json()["study"]["weights"]["groups"] == {}
    assert c.put(f"/api/greenfield-focus/studies/{sid}/weights", json=dict(groups={"nope": 1})).status_code == 422
    saved = c.put(f"/api/greenfield-focus/studies/{sid}/weights", json=dict(groups={"logistics": 100})).json()
    assert saved["study"]["weights"]["groups"] == {"logistics": 100}
    js = json.loads((sub(data, "greenfield_focus") / sid / "results.json").read_text())
    assert js["weights"]["groups"]["logistics"] == 100

    # cost view: no benchmark workbook → empty cells, never filled
    assert all(x["operator_cost_per_fte"] is None for x in saved["result"]["cost_view"])

    t = c.get(f"/api/greenfield-focus/studies/{sid}/template")
    assert t.status_code == 200 and t.content[:2] == b"PK"
    up = c.post(f"/api/greenfield-focus/studies/{sid}/values",
                files={"file": ("v.xlsx", t.content, gf_mime())}).json()
    assert up["import_report"]["candidates_added"] == 0
    x = c.get(f"/api/greenfield-focus/studies/{sid}/export")
    wb = load_workbook(io.BytesIO(x.content))
    assert {"SCORECARD", "WEIGHTS", "VALUES", "ROBUSTNESS", "TO_COLLECT", "COST_VIEW"} <= set(wb.sheetnames)
    assert wb["SCORECARD"]["A4"].fill.fgColor.rgb.endswith("A32020")

    # candidates editable: removing one drops its values
    out = c.put(f"/api/greenfield-focus/studies/{sid}/candidates", json=[cands[1]]).json()
    assert [x["candidate_id"] for x in out["study"]["candidates"]] == ["CAND_02"]
    assert {v["candidate_id"] for v in out["values"]} == {"CAND_02"}
    assert c.get("/api/greenfield-focus/studies/nope").status_code == 404
    assert c.get("/api/greenfield-focus/studies/..%2F..%2Fconfig").status_code == 404
    assert c.post("/api/greenfield-focus/studies", json=dict(label="x", from_run="nope")).status_code == 422


def gf_mime() -> str:
    return "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def test_cost_view_from_benchmarks_kept_apart_from_the_score(tmp_path):
    from backend.location.benchmarks import load_benchmarks
    from demo_data_generator.benchmarks import generate as bench_generate

    book = bench_generate(tmp_path / "benchmarks.xlsx")
    demo.generate(tmp_path / "studies")
    st = gf.StudyStore(tmp_path / "studies", gf.load_config())
    s = st.get(demo.STUDY_ID)
    cv = gf.cost_view(s, load_benchmarks(book))
    assert len(cv) == 5 and cv.operator_cost_per_fte.notna().all()
    assert cv.benchmark_source.str.contains("FICTIONAL").all()
    with_cv, without = st.compute(demo.STUDY_ID, None, cv), st.compute(demo.STUDY_ID)
    assert with_cv["scorecard"] == without["scorecard"]       # cost never enters the score
    assert len(with_cv["cost_view"]) == 5
