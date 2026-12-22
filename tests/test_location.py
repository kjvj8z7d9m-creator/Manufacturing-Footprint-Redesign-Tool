"""Steps 10–11: generic benchmark database (template, import, validation), Center of Gravity, greenfield block.

Everything runs in temporary folders: the repo's data/ is never written (fictional data only).
"""
from __future__ import annotations

import itertools
import shutil

import numpy as np
import openpyxl
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from backend.api.app import create_app
from backend.api.jobs import commands
from backend.location import benchmarks as bm
from backend.location.cog import (
    GREENFIELD_COLUMNS,
    build_instance,
    build_model,
    greenfield_candidates,
    solve,
    unit_transport_cost,
)
from backend.location.run import job_args
from backend.location.run import run as cog_run
from backend.model.io import Consolidated
from backend.optimization.model import write_lp
from demo_data_generator import benchmarks as demo
from tests._truth import DATA, ROOT

CONSOLIDATED = DATA / "03_consolidated" / "consolidated.xlsx"
needs_pipeline = pytest.mark.skipif(not CONSOLIDATED.exists(), reason="demo pipeline outputs not built")


# --------------------------------------------------------------------------- #
# Fixtures
# --------------------------------------------------------------------------- #
@pytest.fixture(scope="module")
def demo_book(tmp_path_factory):
    return demo.generate(tmp_path_factory.mktemp("bench") / "benchmarks.xlsx")


def _meta(**kw):
    return dict(source="FICTIONAL test", year=2025, currency="EUR", confidence="high", comment="") | kw


def tiny_tables(overhead=1e6, module_cap=100e6, labour_pl=30e3, labour_fr=60e3, capex=True) -> dict[str, pd.DataFrame]:
    """2 candidates (Paris area, Warsaw area), road transport only (no sea, no detour). capex=False: no capex."""
    k = 1.0 if capex else 0.0
    loc = pd.DataFrame([
        dict(location_id="LOC_FR", country="FR", region="Europe West", city="Paris", lat=48.86, lon=2.35, fx_to_eur=1.0, **_meta()),
        dict(location_id="LOC_PL", country="PL", region="Europe East", city="Warsaw", lat=52.23, lon=21.01, fx_to_eur=1.0, **_meta()),
    ])
    lab = pd.DataFrame([dict(country=c, location_id=None, operator_cost_per_fte=w, technician_cost_per_fte=w,
                             supervisor_cost_per_fte=w, annual_hours=1600, **_meta()) for c, w in (("FR", labour_fr), ("PL", labour_pl))])
    en = pd.DataFrame([dict(country=c, electricity_per_mwh=100, gas_per_mwh=50, **_meta()) for c in ("FR", "PL")])
    re_ = pd.DataFrame([dict(country=c, land_per_m2=50, plant_construction_per_m2=1000, warehouse_construction_per_m2=500,
                             country_cost_index=1.0, **_meta()) for c in ("FR", "PL")])
    arch = pd.DataFrame([dict(archetype="bottling", capacity_unit_bottles=1e6, capex_per_capacity_unit=0.1e6 * k, site_capex=5e6 * k,
                              fixed_overhead_per_year=overhead, operator_fte_per_capacity_unit=1.0,
                              technician_fte_per_capacity_unit=0.0, supervisor_fte_per_capacity_unit=0.0,
                              plant_m2_per_capacity_unit=10 * k, warehouse_m2_per_capacity_unit=10 * k, land_m2_per_capacity_unit=10 * k,
                              lead_time_months=24, module_capacity_bottles=module_cap, min_modules=1, max_modules=10, **_meta())])
    norms = pd.DataFrame([dict(archetype="bottling", electricity_kwh_per_bottle=0.05, gas_kwh_per_bottle=0.03, **_meta())])
    lg = pd.DataFrame([dict(region=r, flow_type="finished", road_cost_per_unit_km=0.0001, sea_fixed_per_unit=0.03,
                            sea_cost_per_unit_km=0.00001, sea_threshold_km=5000, detour_factor=1.0, **_meta())
                       for r in ("Europe West", "Europe East")])
    return dict(locations=loc, labour=lab, energy=en, real_estate=re_, site_archetypes=arch, operating_norms=norms,
                logistics=lg)


def tiny_data(demand=(("FR", 10e6), ("DE", 10e6), ("PL", 1e6))) -> Consolidated:
    mk = pd.DataFrame([dict(market_id=f"MKT_{c}", country=c, region="", dc_id="") for c, _ in demand])
    dm = pd.DataFrame([dict(product_id="PRD_0001", market_id=f"MKT_{c}", bottles=b) for c, b in demand])
    pr = pd.DataFrame([dict(product_id="PRD_0001", category="Gin", distillery_id="DST_001", liters_per_bottle=0.7)])
    prm = pd.DataFrame([dict(key="wacc", value=0.08), dict(key="amortization_years", value=10),
                        dict(key="annualization_method", value="crf")])
    return Consolidated(dict(demand=dm, markets=mk, products=pr, parameters=prm), {})


def load_tiny(tmp_path, **kw) -> bm.Benchmarks:
    p = bm.write_workbook(tmp_path / "tiny.xlsx", tiny_tables(**kw))
    return bm.load_benchmarks(p)


def solve_tiny(b, settings) -> tuple:
    base = dict(archetype="bottling", n_sites=None, min_sites=1, max_sites=None, transport_only=False,
                max_utilisation=0.85, by_category=False, inbound_bulk=False)
    inst = build_instance(b, tiny_data(), base | settings)
    m = build_model(inst)
    return inst, m, solve(m, inst, {"mip_gap": 1e-6, "random_seed": 0})


def brute_force(inst, transport_only=False, n=None) -> tuple[float, set]:
    """Exhaustive optimum for an uncapacitated instance: each group goes to its cheapest open site."""
    c = inst.candidates.set_index("location_id")
    lanes = inst.lanes.set_index(["location_id", "group_id"])
    d = inst.groups.set_index("group_id").bottles
    best = (np.inf, set())
    for k in range(1, len(c) + 1):
        if n is not None and k != n:
            continue
        for sub in itertools.combinations(c.index, k):
            cost = 0.0 if transport_only else sum(c.at[j, "annual_site_fixed_cost_eur"] + c.at[j, "annual_module_fixed_cost_eur"]
                                                  for j in sub)
            for g, dg in d.items():
                unit = [lanes.at[(j, g), "outbound_eur_per_bottle"]
                        + (0 if transport_only else c.at[j, "variable_cost_eur_per_bottle"]) for j in sub]
                cost += dg * min(unit)
            best = min(best, (cost, set(sub)), key=lambda x: x[0])
    return best


# --------------------------------------------------------------------------- #
# Step 10 — template, import, validation, demo data
# --------------------------------------------------------------------------- #
def test_template_has_every_table_and_required_field(tmp_path):
    p = bm.write_workbook(tmp_path / "t.xlsx")
    wb = openpyxl.load_workbook(p)
    assert "README" in wb.sheetnames
    for name, spec in bm.TABLES.items():
        ws = wb[name]
        header = [c.value for c in ws[1]]
        assert header == spec.columns, name
        marks = dict(zip(header, [c.value for c in ws[2]]))
        for f in spec.required + ["source", "year", "currency", "confidence"]:
            assert marks[f] == "required", (name, f)
        assert str(ws.cell(4, header.index("source") + 1).value).startswith("EXAMPLE")
    # the empty template imports with no data (example rows ignored) → blocking "empty_table"
    b = bm.load_benchmarks(p)
    assert all(len(b[t]) == 0 for t in bm.TABLES)
    assert {f.check_id for f in b.blocking} == {"empty_table"}


def test_demo_benchmarks_complete_fictional_and_reproducible(tmp_path, demo_book):
    b = bm.load_benchmarks(demo_book)
    assert b.status == "ok", b.findings_df
    assert 30 <= len(b["locations"]) <= 45
    for t in bm.TABLES:
        assert b[t].source.str.contains("FICTIONAL").all(), t
    # every country of the demo's demand region set is covered by a candidate in each region
    assert set(b["locations"].region) >= {"Europe West", "North America", "Latin America", "Asia South", "Asia East"}
    again = bm.load_benchmarks(demo.generate(tmp_path / "again.xlsx"))
    assert again.fingerprint == b.fingerprint
    # money in local currency is converted to EUR (India: INR in the workbook)
    lab = b["labour"].set_index("country")
    assert lab.at["IN", "currency"] == "INR" and 3000 < lab.at["IN", "operator_cost_per_fte"] < 8000


def test_import_flags_missing_source_unknown_country_and_bad_values(tmp_path):
    t = tiny_tables()
    t["energy"].loc[0, "source"] = None
    t["energy"].loc[1, "country"] = "XX"
    t["labour"].loc[0, "operator_cost_per_fte"] = -5
    t["real_estate"].loc[0, "land_per_m2"] = None
    t["logistics"].loc[0, "detour_factor"] = 4.0
    t["locations"].loc[1, "currency"] = "ZZZ"
    t["labour"].loc[1, "currency"] = "ZZZ"
    t["site_archetypes"].loc[0, "confidence"] = "certain"
    p = bm.write_workbook(tmp_path / "bad.xlsx", t)
    b = bm.load_benchmarks(p)
    f = b.findings_df
    got = set(zip(f.check_id, f.table))
    assert ("missing_source", "energy") in got
    assert ("unknown_country", "energy") in got
    assert ("negative_value", "labour") in got
    assert ("missing_required", "real_estate") in got
    assert ("out_of_range", "logistics") in got
    assert ("bad_confidence", "site_archetypes") in got
    assert ("coverage_gap", "locations") in got           # PL lost its energy row (country XX)
    assert b.status == "blocking"
    sev = f.set_index("check_id").severity
    assert sev["missing_source"] == "blocking" and sev["unknown_country"] == "blocking"
    # nothing is filled: the missing land price stays missing
    assert pd.isna(b["real_estate"].set_index("country").at["FR", "land_per_m2"])


def test_cog_refuses_blocking_benchmarks(tmp_path):
    t = tiny_tables()
    t["energy"].loc[0, "source"] = None
    p = bm.write_workbook(tmp_path / "bad.xlsx", t)
    from backend.location.run import NotReady
    with pytest.raises(NotReady, match="blocking"):
        cog_run({}, xlsx=CONSOLIDATED, benchmarks_path=p, out_root=tmp_path / "out")


# --------------------------------------------------------------------------- #
# Step 11 — model on a tiny instance with a known optimum
# --------------------------------------------------------------------------- #
def test_transport_only_is_the_demand_weighted_p_median(tmp_path):
    b = load_tiny(tmp_path)
    inst, _, sol = solve_tiny(b, dict(transport_only=True, n_sites=1))
    exp_cost, exp_sites = brute_force(inst, transport_only=True, n=1)
    assert set(sol.sites.location_id) == exp_sites == {"LOC_FR"}     # heavy demand in FR + DE
    assert sol.objective == pytest.approx(exp_cost, rel=1e-6)
    inst, _, sol = solve_tiny(b, dict(transport_only=True, n_sites=2))
    assert set(sol.sites.location_id) == {"LOC_FR", "LOC_PL"}
    a = sol.assignment.set_index("country").location_id
    assert a["FR"] == "LOC_FR" and a["PL"] == "LOC_PL"


@pytest.mark.parametrize("overhead", [0.0, 2e6, 50e6])
def test_full_cost_matches_brute_force(tmp_path, overhead):
    b = load_tiny(tmp_path, overhead=overhead, capex=overhead > 0)
    inst, _, sol = solve_tiny(b, {})
    exp_cost, exp_sites = brute_force(inst)
    assert sol.status == "optimal"
    assert set(sol.sites.location_id) == exp_sites
    assert sol.objective == pytest.approx(exp_cost, rel=1e-5)
    assert sum(sol.costs.values()) == pytest.approx(sol.objective, rel=1e-6)
    if overhead == 50e6:
        assert len(exp_sites) == 1      # fixed costs dominate: one site
    if overhead == 0.0:
        assert len(exp_sites) == 2      # no fixed cost at all: each market served from its cheapest site


def test_n_sites_respected_and_capacity_modules(tmp_path):
    b = load_tiny(tmp_path, overhead=50e6, module_cap=2e6)
    inst, _, sol = solve_tiny(b, dict(n_sites=2))
    assert len(sol.sites) == 2
    for s in sol.sites.itertuples():
        assert s.volume_bottles <= 0.85 * s.modules * s.module_capacity_bottles + 1
        assert 1 <= s.modules <= 10
    assert sol.sites.modules.sum() >= 13          # ceil(21 M / (2 M × 85 %))
    assert sol.assignment.bottles.sum() == pytest.approx(21e6)
    # 21 M bottles cannot be supplied by 1 site of 10 modules × 2 M × 85 % = 17 M
    with pytest.raises(ValueError, match="allow more sites"):
        build_model(build_instance(b, tiny_data(), dict(archetype="bottling", n_sites=1, max_utilisation=0.85)))
    with pytest.raises(ValueError, match="transport_only needs"):
        build_model(build_instance(b, tiny_data(), dict(archetype="bottling", transport_only=True, max_utilisation=0.85)))


def test_sea_formula_beyond_threshold():
    rate = dict(road_cost_per_unit_km=0.0001, sea_fixed_per_unit=0.03, sea_cost_per_unit_km=0.00001,
                sea_threshold_km=3000, detour_factor=1.3)
    c = unit_transport_cost([1000, 5000], rate)
    assert c[0] == pytest.approx(1300 * 0.0001)
    assert c[1] == pytest.approx(0.03 + 6500 * 0.00001)


def test_greenfield_candidates_contract(tmp_path, demo_book):
    b = bm.load_benchmarks(demo_book)
    g = greenfield_candidates(b, "bottling", annualisation=0.15)
    assert list(g.columns) == GREENFIELD_COLUMNS
    assert len(g) == len(b["locations"]) and g.location_id.is_unique
    assert (g.annual_site_fixed_cost_eur > 0).all() and (g.variable_cost_eur_per_bottle > 0).all()
    assert np.allclose(g.variable_cost_eur_per_bottle, g.labour_eur_per_bottle + g.energy_eur_per_bottle)
    assert np.allclose(g.annual_module_fixed_cost_eur, 0.15 * g.capex_per_module_eur)
    assert np.allclose(g.annual_site_fixed_cost_eur, g.overhead_eur + 0.15 * g.site_capex_eur)
    assert np.allclose(g.annual_fixed_cost_eur, g.annual_site_fixed_cost_eur + g.min_modules * g.annual_module_fixed_cost_eur)
    assert set(g.confidence) <= {"high", "medium", "low"} and g.source.str.contains("FICTIONAL").all()
    # location-level labour override (LOC_US_W) is used instead of the country row
    us = g.set_index("location_id")
    assert us.at["LOC_US_W", "labour_eur_per_bottle"] > us.at["LOC_US_E", "labour_eur_per_bottle"]
    # filters, and exclusions instead of silent filling
    eu = greenfield_candidates(b, "bottling", 0.15, regions=["Europe West"])
    assert set(eu.region) == {"Europe West"}
    b.tables["energy"] = b["energy"][b["energy"].country != "FR"]
    g2 = greenfield_candidates(b, "bottling", 0.15)
    assert "LOC_FR" not in set(g2.location_id)
    assert "no energy" in g2.attrs["exclusions"].set_index("location_id").at["LOC_FR", "reason"]
    with pytest.raises(ValueError):
        greenfield_candidates(b, "nope", 0.15)


# --------------------------------------------------------------------------- #
# Full run on the fictional data: outputs, reproducibility
# --------------------------------------------------------------------------- #
@needs_pipeline
def test_run_on_fictional_data_outputs_and_reproducibility(tmp_path, demo_book):
    r1 = cog_run({}, CONSOLIDATED, demo_book, out_root=tmp_path, run_id="a")
    r2 = cog_run({}, CONSOLIDATED, demo_book, out_root=tmp_path, run_id="b")
    for r in (r1, r2):
        assert r["xlsx"].exists() and r["json"].exists()
    s1, s2 = (r["tables"]["SUMMARY"].set_index("item").value for r in (r1, r2))
    assert s1["Solver status"] == "optimal" and s1["Reproducible"] == "yes"
    assert s1["Fingerprint: model"] == s2["Fingerprint: model"]
    assert s1["Total annual cost (EUR)"] == pytest.approx(s2["Total annual cost (EUR)"], rel=1e-9)
    assert list(r1["tables"]["SITES"].location_id) == list(r2["tables"]["SITES"].location_id)
    assert r1["tables"]["ASSIGNMENT"].bottles.sum() == pytest.approx(s1["Demand served (bottles)"], rel=1e-6)
    sheets = set(pd.ExcelFile(r1["xlsx"]).sheet_names)
    assert {"SUMMARY", "COSTS", "SITES", "ASSIGNMENT", "CANDIDATES", "SETTINGS", "SOURCES", "EXCLUSIONS"} <= sheets
    assert s1["Run time (s)"] < 120
    # transport-only with a fixed number of sites
    t = cog_run({"transport_only": True, "n_sites": 4}, CONSOLIDATED, demo_book, out_root=tmp_path, run_id="t")
    assert len(t["tables"]["SITES"]) == 4
    m = build_model(t["instance"])
    assert write_lp(m, None) == t["tables"]["SUMMARY"].set_index("item").value["Fingerprint: model"]


# --------------------------------------------------------------------------- #
# API
# --------------------------------------------------------------------------- #
def test_job_spec_to_cli_args():
    assert job_args("archetype=bottling;n_sites=6;transport_only=1") == [
        "--archetype", "bottling", "--n-sites", "6", "--transport-only"]
    assert commands("center_of_gravity", "n_sites=3") == [["backend.location.run", "--n-sites", "3"]]
    for bad in ("n_sites=3; rm -rf /", "n_sites=abc", "archetype=castle", "foo=1"):
        with pytest.raises(ValueError):
            job_args(bad)


@needs_pipeline
def test_api_location_endpoints(tmp_path):
    root = tmp_path / "root"
    shutil.copytree(ROOT / "config", root / "config")
    shutil.copytree(DATA / "03_consolidated", root / "data" / "03_consolidated")
    c = TestClient(create_app(root, data_dir=root / "data"))
    st = c.get("/api/location/benchmarks").json()
    assert st["exists"] is False and st["status"] == "missing"
    demo.generate(root / "data" / "10_benchmarks" / "benchmarks.xlsx")
    st = c.get("/api/location/benchmarks").json()
    assert st["exists"] and st["status"] == "ok" and len(st["locations"]) >= 30 and "bottling" in st["archetypes"]
    t = c.get("/api/location/benchmarks/template")
    assert t.status_code == 200 and t.content[:2] == b"PK"
    assert c.get("/api/location/settings").json()["archetype"] == "bottling"
    assert c.get("/api/location/runs").json() == []
    cog_run({"n_sites": 7}, root / "data" / "03_consolidated" / "consolidated.xlsx", root / "data" / "10_benchmarks" / "benchmarks.xlsx",
            out_root=root / "data" / "08_center_of_gravity", run_id="r1")
    runs = c.get("/api/location/runs").json()
    assert [r["run_id"] for r in runs] == ["r1"] and runs[0]["sites_opened"] == 7
    res = c.get("/api/location/runs/r1").json()
    assert {"summary", "costs", "sites", "assignment", "candidates", "sources"} <= set(res)
    assert c.get("/api/location/runs/..%2F..%2Fconfig").status_code == 404
    assert c.get("/api/location/runs/nope").status_code == 404
    assert c.post("/api/location/runs", json={"transport_only": True}).status_code == 422
    assert c.post("/api/location/runs", json={"archetype": "castle"}).status_code == 422
    assert c.post("/api/location/runs", json={"n_sites": 0}).status_code == 422
