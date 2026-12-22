"""P4 tests: the MILP on a hand-made instance with a known optimum, then on the round-2 data."""
from __future__ import annotations

import os

import pandas as pd
import pytest

from backend.model.constraints import compile_constraints
from backend.model.costs import unit_costs
from backend.optimization.model import Instance, OptionNotAvailable, build_instance, build_model, solve
from backend.optimization.run import NotReady, load_config
from backend.optimization.run import run as optimise

EXACT = {"time_limit_s": 60, "mip_gap": 1e-9}


# --------------------------------------------------------------------------- #
# Tiny instance: 2 sites, 3 lines, 3 products, 2 DCs
# --------------------------------------------------------------------------- #
def tiny(**over) -> Instance:
    """Site A has the only aged line, so it must stay open. Closing B and moving P1 to A costs
    100 (A fixed) + 10 (B closure, annualised) + 20 (lines A1, A2) + 80 (variable: 30 + 30 + 20)
    + 55 (FG: 15 + 30 + 10) + 6 (transfer 30 btl × 1 EUR × 0.2) = 271.
    Keeping B open costs 410 (an extra 100 site fixed + 10 line fixed + dearer B1 line)."""
    sites = pd.DataFrame(dict(site_id=["A", "B"], fixed_cost_eur=[100.0, 100.0], closure_cost_eur=[50.0, 50.0],
                              closure_annualised_eur=[10.0, 10.0], locked_open=[False, False],
                              forced_closed=[False, False]))
    lines = pd.DataFrame(dict(line_id=["A1", "A2", "B1"], site_id=["A", "A", "B"], liquid_type=["clear", "aged", "clear"],
                              capacity_bottles=[100.0, 100.0, 100.0], fixed_cost_eur=[10.0, 10.0, 10.0]))
    pairs = pd.DataFrame(dict(product_id=["P1", "P1", "P2", "P2", "P3"], line_id=["A1", "B1", "A1", "B1", "A2"],
                              site_id=["A", "B", "A", "B", "A"], variable_conversion=[1.0, 2.0, 1.0, 2.0, 1.0],
                              dry_goods=[0.0] * 5, bulk=[0.0] * 5, allowed=[True] * 5))
    demand = pd.DataFrame(dict(product_id=["P1", "P2", "P3"], dc_id=["K1", "K2", "K1"], bottles=[30.0, 30.0, 20.0]))
    fg = pd.DataFrame(dict(site_id=["A", "A", "B", "B"], dc_id=["K1", "K2", "K1", "K2"],
                           fg_eur_per_bottle=[0.5, 1.0, 1.0, 0.5]))
    baseline = pd.DataFrame(dict(product_id=["P1", "P2", "P3"], site_id=["B", "A", "A"], bottles=[30.0, 30.0, 20.0]))
    kw = dict(sites=sites, lines=lines, pairs=pairs, demand=demand, fg=fg, baseline=baseline,
              transfer_cost_per_bottle=1.0, annualisation=0.2,
              bounds=pd.DataFrame(columns=["constraint_id", "kind", "product_id", "site_ids", "bottles"]),
              limits={"max_capex": None, "max_closures": None},
              options={"greenfield": False, "copacking": False, "line_conversion": False}, applied_constraints=[])
    kw.update(over)
    return Instance(**kw)


def test_tiny_instance_known_optimum():
    inst = tiny()
    sol = solve(build_model(inst), inst, EXACT)
    assert sol.status == "optimal"
    assert sol.objective == pytest.approx(271.0, abs=1e-6)
    assert sol.o.to_dict() == {"A": 1, "B": 0}
    assert sol.u.to_dict() == {"A1": 1, "A2": 1, "B1": 0}
    assert sol.t.set_index(["product_id", "site_id"]).bottles.to_dict() == pytest.approx({("P1", "B"): 30.0})
    assert sol.costs["site_fixed"] == pytest.approx(100) and sol.costs["closure_annualised"] == pytest.approx(10)
    assert sol.costs["fg_transport"] == pytest.approx(55) and sol.costs["transfer_annualised"] == pytest.approx(6)


def test_tiny_instance_lock_keeps_site_open():
    inst = tiny()
    inst.sites.loc[inst.sites.site_id == "B", "locked_open"] = True
    sol = solve(build_model(inst), inst, EXACT)
    assert sol.o["B"] == 1
    # B is open anyway: P1 still moves to the cheaper line A1, B1 is stopped (saves its fixed cost)
    assert sol.objective == pytest.approx(100 + 100 + 20 + 80 + 55 + 6)


def test_tiny_instance_min_production_and_max_closures():
    bounds = pd.DataFrame([dict(constraint_id="X", kind="min", product_id="P1", site_ids="B", bottles=30.0)])
    sol = solve(build_model(tiny(bounds=bounds)), tiny(bounds=bounds), EXACT)
    assert sol.o["B"] == 1 and sol.x.set_index("line_id").bottles.get("B1", 0) == pytest.approx(30)
    inst = tiny(limits={"max_capex": None, "max_closures": 0})
    assert solve(build_model(inst), inst, EXACT).o.sum() == 2


def test_tiny_instance_capacity_forces_second_site():
    inst = tiny()
    inst.lines.loc[inst.lines.line_id == "A1", "capacity_bottles"] = 40.0   # A1 cannot take P1 + P2 (60)
    sol = solve(build_model(inst), inst, EXACT)
    assert sol.o["B"] == 1
    vol = sol.x.groupby("line_id").bottles.sum()
    assert vol["A1"] <= 40 + 1e-6


def test_validated_option_is_refused():
    from tests._truth import truth
    d = truth()
    comp = compile_constraints(d)
    comp.options["line_conversion"] = True
    with pytest.raises(OptionNotAvailable):
        build_instance(d, comp, unit_costs(d))


# --------------------------------------------------------------------------- #
# Round-2 data (READINESS = YES)
# --------------------------------------------------------------------------- #
@pytest.fixture(scope="module")
def result(round2):
    cfg = load_config()
    cfg["solver"] = {**cfg.get("solver", {}), "mip_gap": 0.01, "log": False}
    # scenario "opti" of config/scenarios.yaml (closure cap), with one near-optimal alternative
    return optimise("opti", xlsx=round2["xlsx"], cfg=cfg, out_root=round2["dir"] / "scenarios",
                    model_dir=round2["dir"] / "model", alternatives=1)


def test_run_ready_and_solved(result):
    assert result["stamp"].startswith("VALIDATED")
    assert result["solution"].status in ("optimal", "time_limit")
    assert result["solution"].gap <= 0.01 + 1e-9
    # spec P4: < 5 min on a consultant's laptop; shared CI runners and 2-core sandboxes are slower and vary
    limit = 300 if not os.environ.get("CI") else 480
    assert result["run_seconds"] < limit


def test_no_forbidden_pair_used(result, round2):
    comp = compile_constraints(round2["data"])
    used = result["solution"].x.merge(comp.forbidden, on=["product_id", "line_id"])
    assert used.empty, used.head()


def test_french_sites_open(result, round2):
    s = round2["data"]["sites"]
    fr = s[(s.country == "FR") & (s.site_type == "bottling")].site_id
    assert len(fr) and (result["solution"].o[fr] == 1).all()


@pytest.mark.parametrize("tag,where", [("single_malt_scotch", ("zone", "Scotland")), ("cognac", ("zone", "Cognac")),
                                       ("agave_100", ("country", "MX"))])
def test_origin_products_bottled_in_their_zone(result, round2, tag, where):
    d = round2["data"]
    p = d["products"]
    pids = set(p.product_id[p.origin_tag.fillna("").str.contains(tag)])
    s = d["sites"].set_index("site_id")
    x = result["solution"].x
    sites_used = set(x.site_id[x.product_id.isin(pids)])
    assert pids and sites_used
    assert all(s.at[sid, where[0]] == where[1] for sid in sites_used), sites_used


def test_gold_and_crystal_never_share_a_line(result, round2):
    lt = round2["data"]["products"].set_index("product_id").liquid_type
    x = result["solution"].x.assign(product_lt=lambda d: d.product_id.map(lt))
    per_line = x.groupby("line_id").product_lt.nunique()
    assert (per_line == 1).all()
    line_lt = result["instance"].lines.set_index("line_id").liquid_type
    assert (x["product_lt"] == x.line_id.map(line_lt)).all()


def test_capacities_respected(result):
    vol = result["solution"].x.groupby("line_id").bottles.sum()
    cap = result["instance"].lines.set_index("line_id").capacity_bottles
    assert result["instance"].max_utilisation == pytest.approx(0.85)          # C014
    assert (vol <= 0.85 * cap.reindex(vol.index) * (1 + 1e-6)).all()
    active = result["solution"].u
    assert set(vol.index) <= set(active.index[active == 1])


def test_demand_met(result):
    served = result["solution"].y.groupby(["product_id", "dc_id"]).bottles.sum()
    dem = result["instance"].demand.set_index(["product_id", "dc_id"]).bottles
    gap = (served.reindex(dem.index).fillna(0) - dem).abs()
    assert (gap <= 1e-3 * dem + 2).all()          # solver tolerance; volumes < 1 bottle are dropped


def test_baseline_scenario_matches_baseline_cost(result):
    c = result["baseline_check"]
    assert c["result"] == "PASS"
    assert abs(c["rel_diff"]) < 0.01


def test_optimised_cost_not_above_baseline(result):
    assert result["solution"].objective <= result["baseline"].objective


def test_outputs_written(result):
    sheets = set(pd.ExcelFile(result["xlsx"]).sheet_names)
    assert {"SUMMARY", "SAVINGS_BY_LEVER", "SITES", "LINES", "ALLOCATION", "FLOWS", "CONSTRAINTS"} <= sheets
    assert result["json"].exists() and (result["out_dir"] / "constraints_snapshot.yaml").exists()
    flows = result["tables"]["FLOWS"]
    assert flows[["site_lat", "site_lon", "dc_lat", "dc_lon"]].notna().all().all()
    lever = result["tables"]["SAVINGS_BY_LEVER"].set_index("lever")
    parts = lever.drop("TOTAL")
    assert parts.savings_eur.sum() == pytest.approx(lever.at["TOTAL", "savings_eur"], rel=1e-9)


def test_projects_log_matches_closures_and_transfers(result):
    pr = result["tables"]["PROJECTS"]
    sites = result["tables"]["SITES"]
    closed = set(sites[(sites.status == "CLOSED") & (sites.volume_before > 0)].site_id)
    assert set(pr[pr.type == "Site closure"].from_site) == closed
    tr = pr[pr.type == "Volume transfer"]
    alloc = result["tables"]["ALLOCATION"]
    moved = -alloc.change.clip(upper=0).sum()
    assert tr.bottles.sum() == pytest.approx(moved, rel=0.02)
    assert pr.project_id.is_unique
    assert "PROJECTS" in pd.ExcelFile(result["xlsx"]).sheet_names


def test_gate_refuses_when_not_ready(tmp_path):
    from backend.ingestion.engine import run as ingest
    from backend.ingestion.export import write_consolidated
    from backend.model.io import load_consolidated
    from backend.quality.report import run_quality, write_report
    from tests._truth import ROUND1

    xlsx = write_consolidated(ingest(exclude_deliveries=ROUND1), tmp_path / "round1.xlsx")
    write_report(run_quality(load_consolidated(xlsx), decisions_path=None), xlsx, xlsx.with_name("qa_report.json"))
    with pytest.raises(NotReady, match="READINESS = NO"):
        optimise("refused", xlsx=xlsx, out_root=tmp_path / "scenarios", model_dir=tmp_path / "model")
    assert not (tmp_path / "scenarios" / "refused").exists()


def test_french_sites_keep_half_their_volume(result, round2):
    """C013: French sites are not only kept open (C006) but keep ≥ 50 % of their current volume."""
    s = round2["data"]["sites"]
    fr = s[(s.country == "FR") & (s.site_type == "bottling")].site_id
    base = round2["data"]["baseline_allocation"].groupby("site_id").bottles.sum()
    vol = result["solution"].x.groupby("site_id").bottles.sum()
    for sid in fr:
        assert vol.get(sid, 0) >= 0.5 * base.get(sid, 0) * (1 - 1e-6), sid


def test_c007_kelavell_gin_stays_in_milan(result):
    x = result["solution"].x
    p = x[x.product_id == "PRD_0136"]
    assert set(p.site_id) == {"BTL_015"}
    assert result["solution"].o["BTL_015"] == 1


def test_scenario_closure_cap_applied(result):
    assert "C009" in result["instance"].applied_constraints
    assert int((result["solution"].o == 0).sum()) <= 8
    snap = (result["out_dir"] / "constraints_snapshot.yaml").read_text(encoding="utf-8")
    assert "value: 8" in snap


def test_alternative_is_a_different_footprint_within_tolerance(result):
    alt = result["alternatives"]
    assert alt.iloc[0]["name"] == "best"
    best = result["solution"]
    for a in result["alternative_solutions"]:
        assert not (a.o == best.o).all()                       # another set of open sites
        assert a.objective >= best.objective - 1e-6            # best = cheapest found
        assert a.objective <= best.objective * 1.01 + 1e-6
    for i in range(1, len(alt)):
        assert (result["out_dir"] / "alternatives" / f"alt_{i}" / "results.xlsx").exists()


def test_tiny_instance_alternative_footprint():
    from backend.optimization.model import exclude_footprint
    inst = tiny()
    m = build_model(inst)
    best = solve(m, inst, EXACT)
    assert exclude_footprint(m, best.o)
    alt = solve(m, inst, EXACT)
    assert alt.o.to_dict() == {"A": 1, "B": 1}          # the only other feasible footprint (A must stay open)
    assert alt.objective > best.objective


def test_scenario_overrides_only_status_and_value(tmp_path):
    from backend.model.constraints import DEFAULT_PATH, load_register
    from backend.optimization.run import effective_register
    out = effective_register(DEFAULT_PATH, {"C009": {"status": "validated", "value": 3}}, tmp_path / "r.yaml")
    c9 = {c.id: c for c in load_register(out).constraints}["C009"]
    assert c9.is_applied and c9.value == 3
    with pytest.raises(ValueError):
        effective_register(DEFAULT_PATH, {"C009": {"scope": {"country": "FR"}}}, tmp_path / "r2.yaml")
    with pytest.raises(ValueError):
        effective_register(DEFAULT_PATH, {"C999": {"status": "validated"}}, tmp_path / "r3.yaml")


# --------------------------------------------------------------------------- #
# Determinism: same data + same register + same settings ⇒ same model ⇒ same result
# --------------------------------------------------------------------------- #
_BUILD = """
from tests._truth import truth
from backend.model.constraints import compile_constraints
from backend.model.costs import unit_costs
from backend.optimization.model import build_instance, build_model, write_lp
d = truth()
print(write_lp(build_model(build_instance(d, compile_constraints(d), unit_costs(d))), None))
"""


def test_model_identical_across_processes():
    """The model is rebuilt in two separate Python processes with different hash seeds (which change the
    iteration order of Python sets): the equations written for the solver must be byte-identical."""
    import os
    import subprocess
    import sys

    from tests._truth import ROOT
    out = []
    for seed in ("1", "12345"):
        env = {**os.environ, "PYTHONHASHSEED": seed, "PYTHONPATH": str(ROOT)}
        r = subprocess.run([sys.executable, "-c", _BUILD], cwd=ROOT, env=env, capture_output=True, text=True, check=True)
        out.append(r.stdout.strip().splitlines()[-1])
    assert out[0] == out[1] and len(out[0]) == 64


def test_same_model_same_solution():
    inst = tiny()
    a, b = solve(build_model(inst), inst, EXACT), solve(build_model(inst), inst, EXACT)
    assert a.objective == b.objective
    pd.testing.assert_frame_equal(a.x, b.x)
    assert a.o.equals(b.o) and a.u.equals(b.u)


def test_model_card_and_fingerprints_in_results(result):
    card = result["tables"]["MODEL"].set_index("block")
    assert {"x", "y", "o", "u", "t", "demand", "capacity", "site_volume", "max_closures"} <= set(card.index)
    assert card.at["o", "fixed"] == 3                                  # the French sites (C006)
    s = result["tables"]["SUMMARY"].set_index("item").value
    assert len(s["Model fingerprint"]) == 64 and len(s["Data fingerprint"]) == 64
    assert (result["out_dir"] / "model.lp.gz").exists()


def test_reproducible_flag_counts_every_solve():
    """One solve stopped by the clock (best or alternative) makes the whole scenario not reproducible."""
    from backend.optimization.results import _reproducible_row
    inst = tiny()
    sol = solve(build_model(inst), inst, EXACT)
    ok = pd.DataFrame(dict(solver_status=["optimal", "node_limit"]))
    bad = pd.DataFrame(dict(solver_status=["optimal", "time_limit", "optimal"]))
    assert _reproducible_row({"alternatives": ok}, sol)[1] == "yes"
    row = _reproducible_row({"alternatives": bad}, sol)
    assert row[1] == "NOT GUARANTEED" and "1 of 3" in row[2]


def test_node_limit_is_passed_to_the_solver():
    inst = tiny()
    sol = solve(build_model(inst), inst, {**EXACT, "max_nodes": 1})
    assert sol.status in ("optimal", "node_limit")     # the tiny model is solved at the root node
    assert sol.objective == pytest.approx(271.0)


# --------------------------------------------------------------------------- #
# Sensitivity and PowerPoint pack
# --------------------------------------------------------------------------- #
def test_sensitivity_changes_apply_in_memory_only():
    from backend.optimization.sensitivity import apply_changes
    inst = tiny()
    mod = apply_changes(inst, {"transfer_cost_per_bottle": 10, "fg_transport": 1.2, "max_line_utilisation": 0.8,
                               "site_fixed": 0.5})
    assert mod.transfer_cost_per_bottle == pytest.approx(10 * inst.transfer_cost_per_bottle)
    assert list(mod.fg.fg_eur_per_bottle) == pytest.approx(list(inst.fg.fg_eur_per_bottle * 1.2))
    assert mod.max_utilisation == 0.8 and inst.max_utilisation == 1.0          # the original is untouched
    assert list(mod.sites.fixed_cost_eur) == [50.0, 50.0] and list(inst.sites.fixed_cost_eur) == [100.0, 100.0]
    with pytest.raises(ValueError):
        apply_changes(inst, {"magic": 2})
    # cheaper transfers can only make the optimum cheaper or equal
    assert solve(build_model(apply_changes(inst, {"transfer_cost_per_bottle": 0})), inst, EXACT).objective \
        <= solve(build_model(inst), inst, EXACT).objective + 1e-6


def test_powerpoint_pack_from_results(result, tmp_path):
    from pptx import Presentation

    from backend.reporting.deck import build, load_results
    res = load_results(result["out_dir"].parent)
    assert [r["scenario"] for r in res] == ["opti"]
    out = build(res, tmp_path / "pack.pptx")
    prs = Presentation(str(out))
    texts = " ".join(sh.text_frame.text for s in prs.slides for sh in s.shapes if sh.has_text_frame)
    assert len(prs.slides) >= 7
    assert "Opti" in texts and "fictional data" in texts
    charts = [sh for s in prs.slides for sh in s.shapes if sh.has_chart]
    assert charts                                                     # native, editable charts


# --------------------------------------------------------------------------- #
# Qualification of a product on a new site (step 2: credibility of transfers)
# --------------------------------------------------------------------------- #
def test_qualification_cost_is_paid_once_per_new_product_site():
    """Moving P1 from B to A makes (P1, A) a new pair: the one-off qualification Q is annualised (× 0.2)."""
    inst = tiny(qualification_cost=100.0)
    sol = solve(build_model(inst), inst, EXACT)
    assert sol.o["B"] == 0                                        # the move is still worth it (271 + 20 < 410)
    assert sol.objective == pytest.approx(271.0 + 0.2 * 100.0)
    assert sol.costs["transfer_annualised"] == pytest.approx(6 + 20)
    assert sol.one_off == pytest.approx(50 + 30 + 100)            # closure + 30 btl × 1 EUR + qualification


def test_high_qualification_cost_keeps_the_product_where_it_is():
    inst = tiny(qualification_cost=1000.0)                        # 271 + 200 > 410: keep P1 on B
    sol = solve(build_model(inst), inst, EXACT)
    assert sol.o["B"] == 1 and sol.objective == pytest.approx(410.0)
    assert ("P1", "B") in set(zip(sol.x.product_id, sol.x.site_id))


def test_no_qualification_variables_on_the_baseline_pairs():
    m = build_model(tiny(qualification_cost=100.0))
    assert set(m.N) == {("P1", "A"), ("P2", "B")}                 # pairs allowed but not bottled today


def test_minimum_volume_for_a_new_product_site():
    """A new product × site must carry at least min(Vmin, demand of the product)."""
    inst = tiny(qualification_cost=1.0, min_new_volume=1e9)       # Vmin above every demand → whole demand
    sol = solve(build_model(inst), inst, EXACT)
    base = set(zip(inst.baseline.product_id, inst.baseline.site_id))
    vol = sol.x.groupby(["product_id", "site_id"]).bottles.sum()
    demand = inst.demand.groupby("product_id").bottles.sum()
    for (p, s), v in vol.items():
        if (p, s) not in base:
            assert v == pytest.approx(demand[p])


def test_one_off_transfers_reported_with_qualifications():
    from backend.optimization.results import new_product_sites, one_off_transfers
    inst = tiny(qualification_cost=100.0)
    sol = solve(build_model(inst), inst, EXACT)
    assert new_product_sites(sol, inst) == {("P1", "A")}
    assert one_off_transfers(sol, inst) == pytest.approx(30 * 1.0 + 100.0)


def test_each_run_has_its_own_folder_and_meta(result):
    from backend.optimization import library
    assert result["out_dir"].name == result["run_id"] and result["run_id"].startswith("opti-")
    meta = library.read_meta(result["out_dir"])
    assert meta["scenario"] == "opti" and meta["parent_run_id"] is None and not meta["archived"]
    assert meta["data_fingerprint"] == result["fingerprints"]["data"] and meta["solver_status"] == result["solution"].status


def test_rerun_from_an_unknown_parent_is_refused(round2, tmp_path):
    with pytest.raises(ValueError):
        optimise("opti", xlsx=round2["xlsx"], out_root=tmp_path / "scenarios", parent="does-not-exist")


# --------------------------------------------------------------------------- #
# Step 4b / 5: run settings (objective, closure rules) and the DC layer
# --------------------------------------------------------------------------- #
def test_recurring_only_objective_reports_one_offs_but_does_not_optimise_them():
    sites = tiny().sites.assign(closure_annualised_eur=[1000.0, 1000.0], closure_cost_eur=[5000.0, 5000.0])
    net = tiny(sites=sites)
    sol = solve(build_model(net), net, EXACT)
    assert sol.o["B"] == 1                                         # closing B costs 1000 a year: keep it
    rec = tiny(sites=sites.copy(), objective="recurring_only")
    sol2 = solve(build_model(rec), rec, EXACT)
    assert sol2.o["B"] == 0                                        # one-offs ignored by the optimiser…
    assert sol2.costs["closure_annualised"] == pytest.approx(1000)  # …but still costed and reported
    assert sol2.objective == pytest.approx(sum(sol2.costs.values()))


def test_settings_are_checked():
    from backend.optimization.run import check_settings
    assert check_settings({"objective": "recurring_only", "optimise_dc": True, "max_dc_closures": 2})
    for bad in ({"teleport": 1}, {"objective": "max_profit"}, {"optimise_dc": "yes"}, {"max_site_closures": -1},
                {"max_site_closures": True}):
        with pytest.raises(ValueError):
            check_settings(bad)


def test_no_site_closure_setting_locks_every_site():
    from backend.optimization.run import apply_settings
    inst = apply_settings(tiny(), {"allow_site_closures": False}, None, None, {})
    sol = solve(build_model(inst), inst, EXACT)
    assert sol.o.to_dict() == {"A": 1, "B": 1}


def _dc_instance(**over):
    """Two DCs (K1 near market M1, K2 near M2). K2 is expensive to run: with the DC layer it closes and M2 is
    served from K1 at a higher last-mile cost (10 + 30 × 0.5 = 25 < 100 of K2 fixed cost)."""
    from backend.model.costs import DcNetwork
    dcs = pd.DataFrame(dict(dc_id=["K1", "K2"], name=["K1", "K2"], region=["R", "R"], lat=[0.0, 0.0], lon=[0.0, 1.0],
                            fixed_cost_eur=[10.0, 100.0], closure_cost_eur=[50.0, 50.0],
                            closure_annualised_eur=[10.0, 10.0]))
    lm = pd.DataFrame(dict(market_id=["M1", "M1", "M2", "M2"], dc_id=["K1", "K2", "K1", "K2"], km=[1, 2, 2, 1],
                           eur_per_bottle=[0.1, 0.5, 0.5, 0.1], current=[True, False, False, True]))
    md = pd.DataFrame(dict(product_id=["P1", "P2", "P3"], market_id=["M1", "M2", "M1"], bottles=[30.0, 30.0, 20.0]))
    dcn = DcNetwork(dcs, lm, md, pd.DataFrame(columns=["component", "key", "message"]))
    return tiny(dc=dcn, **over)


def test_dc_layer_closes_an_expensive_dc_and_reassigns_its_market():
    inst = _dc_instance()
    sol = solve(build_model(inst), inst, EXACT)
    assert sol.w.to_dict() == {"K1": 1, "K2": 0}
    assert set(zip(sol.f.market_id, sol.f.dc_id)) == {("M1", "K1"), ("M2", "K1")}
    assert sol.costs["dc_fixed"] == pytest.approx(10) and sol.costs["dc_closure_annualised"] == pytest.approx(10)
    assert sol.costs["last_mile_transport"] == pytest.approx(50 * 0.1 + 30 * 0.5)
    lock = _dc_instance(limits={"max_capex": None, "max_closures": None, "max_dc_closures": 0})
    sol2 = solve(build_model(lock), lock, EXACT)
    assert sol2.w.to_dict() == {"K1": 1, "K2": 1}


def test_dc_layer_baseline_keeps_todays_dcs():
    from backend.optimization.model import baseline_solution
    inst = _dc_instance()
    flows = pd.DataFrame(dict(product_id=["P1", "P2", "P3"], site_id=["B", "A", "A"], dc_id=["K1", "K2", "K1"],
                              bottles=[30.0, 30.0, 20.0]))
    base = baseline_solution(inst, flows)
    assert base.w.to_dict() == {"K1": 1, "K2": 1} and base.costs["dc_fixed"] == pytest.approx(110)
    assert base.costs["last_mile_transport"] == pytest.approx(50 * 0.1 + 30 * 0.1)


def test_infeasibility_diagnosis_tests_one_rule_at_a_time(monkeypatch):
    """The diagnosis switches off one applied rule at a time and reports those that make the model feasible;
    it never changes the register. (Solver mocked: only the logic is tested here.)"""
    import backend.optimization.run as R
    from backend.model.constraints import compile_constraints
    from backend.model.costs import unit_costs
    from tests._truth import truth
    d = truth()
    comp = compile_constraints(d)
    applied = [c.id for c in comp.register.constraints if c.is_applied]
    culprit = applied[0]

    def fake_solve(m, inst, cfg=None, zero=1.0):
        if culprit in inst.applied_constraints:
            raise RuntimeError("No feasible solution found (solver status: infeasible).")
        return None
    monkeypatch.setattr(R, "solve", fake_solve)
    monkeypatch.setattr(R, "build_model", lambda inst, *a, **k: None)
    diag = R.diagnose_infeasibility(d, comp, unit_costs(d), {}, {}, max_tests=3)
    assert diag["tested"] == min(3, len(applied))
    assert [t["constraint_id"] for t in diag["tests"] if t["feasible_without"]] == [culprit]
    assert all(c.is_applied for c in comp.register.constraints if c.id in applied)   # register untouched


# --------------------------------------------------------------------------- #
# Step 12: greenfield sites in the network model
# --------------------------------------------------------------------------- #
def _gf_instance(site_capex: float, **over):
    """tiny() + a greenfield candidate G (closed today) with one clear module of capacity 100 and a cheap
    variable cost; opening it costs its recurring overhead (5) and annualised capex (0.2 × capex)."""
    base = tiny()
    sites = pd.concat([base.sites, pd.DataFrame([dict(site_id="GF_X", fixed_cost_eur=5.0, closure_cost_eur=0.0,
                                                      closure_annualised_eur=0.0, locked_open=False,
                                                      forced_closed=False)])], ignore_index=True)
    lines = pd.concat([base.lines, pd.DataFrame([dict(line_id="GF_X_clear_1", site_id="GF_X", liquid_type="clear",
                                                      capacity_bottles=100.0, fixed_cost_eur=0.0)])], ignore_index=True)
    pairs = pd.concat([base.pairs, pd.DataFrame([dict(product_id=p, line_id="GF_X_clear_1", site_id="GF_X",
                                                      variable_conversion=0.0, dry_goods=0.0, bulk=0.0, allowed=True)
                                                 for p in ("P1", "P2")])], ignore_index=True)
    fg = pd.concat([base.fg, pd.DataFrame(dict(site_id=["GF_X", "GF_X"], dc_id=["K1", "K2"],
                                               fg_eur_per_bottle=[0.5, 0.5]))], ignore_index=True)
    gf = pd.DataFrame([dict(site_id="GF_X", location_id="X", name="Greenfield X", city="X", country="XX",
                            region="R", lat=0.0, lon=0.0, site_capex_eur=site_capex, capex_per_module_eur=0.0)])
    return tiny(sites=sites, lines=lines, pairs=pairs, fg=fg, greenfield=gf, **over)


def test_greenfield_opens_when_worth_it_and_not_otherwise():
    cheap = _gf_instance(site_capex=10.0)
    sol = solve(build_model(cheap), cheap, EXACT)
    assert sol.o["GF_X"] == 1 and sol.costs["greenfield_capex_annualised"] == pytest.approx(2.0)
    assert sol.x[sol.x.site_id == "GF_X"].bottles.sum() > 0
    dear = _gf_instance(site_capex=10_000.0)
    sol2 = solve(build_model(dear), dear, EXACT)
    assert sol2.o["GF_X"] == 0 and sol2.costs["greenfield_capex_annualised"] == pytest.approx(0.0)


def test_greenfield_is_not_a_closure_and_is_absent_from_the_baseline():
    from backend.optimization.model import baseline_solution
    inst = _gf_instance(site_capex=10.0, limits={"max_capex": None, "max_closures": 0, "max_greenfields": 0})
    sol = solve(build_model(inst), inst, EXACT)
    assert sol.o["GF_X"] == 0 and sol.o["A"] == 1 and sol.o["B"] == 1   # 0 closures allowed, GF not counted as one
    flows = pd.DataFrame(dict(product_id=["P1", "P2", "P3"], site_id=["B", "A", "A"], dc_id=["K1", "K2", "K1"],
                              bottles=[30.0, 30.0, 20.0]))
    base = baseline_solution(_gf_instance(site_capex=10.0), flows)
    assert base.o["GF_X"] == 0 and base.u["GF_X_clear_1"] == 0 and base.costs["greenfield_capex_annualised"] == 0


def test_greenfield_candidates_from_benchmarks(tmp_path, monkeypatch):
    """Integration: candidates generated from the fictional benchmark database, one per region, products under a
    bottling rule of origin never allowed there."""
    import backend.location.benchmarks as B
    from backend.model.constraints import compile_constraints
    from backend.model.costs import unit_costs
    from backend.optimization.greenfield import GF_PREFIX, _origin_restricted_products, add_greenfield
    from demo_data_generator.benchmarks import generate
    from tests._truth import truth
    path = generate(tmp_path / "benchmarks.xlsx")
    real = B.load_benchmarks
    monkeypatch.setattr(B, "load_benchmarks", lambda *a, **k: real(path))
    d = truth()
    comp = compile_constraints(d)
    uc = unit_costs(d)
    inst = build_instance(d, comp, uc)
    gf = add_greenfield(inst, d, uc, comp, {"greenfield": {"max_candidates": 4, "max_modules": 2}}, max_greenfields=1)
    assert 1 <= len(gf.greenfield) <= 4 and gf.greenfield.region.is_unique
    assert gf.limits["max_greenfields"] == 1 and gf.options["greenfield"]
    new_lines = gf.lines[gf.lines.site_id.str.startswith(GF_PREFIX)]
    assert set(new_lines.groupby("site_id").size()) <= {4}                       # 2 modules × 2 liquid types
    restricted = _origin_restricted_products(d, comp)
    gf_pairs = gf.pairs[gf.pairs.site_id.str.startswith(GF_PREFIX)]
    assert restricted and not set(gf_pairs.product_id) & restricted
    assert len(gf.exclusions) == len(inst.exclusions)                           # candidates never block a run
