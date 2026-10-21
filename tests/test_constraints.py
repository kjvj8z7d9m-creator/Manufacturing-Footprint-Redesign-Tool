"""P3 tests: constraint register loading, compilation and feasibility checks."""
from __future__ import annotations

from pathlib import Path

import pandas as pd
import yaml

from backend.model.constraints import Constraint, Register, compile_constraints, load_register
from tests._truth import ROOT, copy_of, truth


def _compiled(data=None, register=None):
    return compile_constraints(data or truth(), register or load_register())


def test_register_loads_without_errors():
    reg = load_register()
    assert not reg.errors
    assert {c.type for c in reg.constraints} >= {"liquid_segregation", "origin_rule", "site_lock_open",
                                                 "min_production", "max_capex"}


def test_invalid_constraints_are_rejected(tmp_path=None):
    p = ROOT / "data" / "_tmp_constraints.yaml"
    p.write_text(yaml.safe_dump({"constraints": [
        {"id": "X1", "type": "teleport_bottles", "status": "validated"},
        {"id": "X2", "type": "origin_rule", "scope": {"origin_tag": "cognac"}, "status": "validated"},
        {"id": "X3", "type": "site_lock_open", "scope": {"colour": "red"}, "status": "validated"},
        {"id": "X4", "type": "min_production", "scope": {"product_id": "PRD_0001"}, "min_share": 2,
         "status": "validated"},
    ]}), encoding="utf-8")
    try:
        reg = load_register(p)
    finally:
        p.unlink()
    assert not reg.constraints
    assert {e["id"] for e in reg.errors} == {"X1", "X2", "X3", "X4"}
    comp = _compiled(register=reg)
    assert (comp.findings.severity == "blocking").sum() == 4


def test_truth_is_feasible_under_validated_constraints():
    comp = _compiled()
    assert not comp.is_blocking, comp.findings[comp.findings.severity == "blocking"].head()
    assert (comp.allowed_lines.allowed_lines > 0).all()


def test_liquid_segregation_gold_vs_crystal():
    d = truth()
    comp = _compiled()
    f = comp.forbidden.merge(d["products"][["product_id", "liquid_type"]], on="product_id") \
        .merge(d["lines"][["line_id", "liquid_type"]], on="line_id", suffixes=("_p", "_l"))
    seg = f[f.constraint_id == "C001"]
    assert (seg.liquid_type_p != seg.liquid_type_l).all()
    n_pairs = sum((d["products"].liquid_type == lt).sum() * (d["lines"].liquid_type != lt).sum()
                  for lt in ("clear", "aged"))
    assert len(seg) == n_pairs


def _allowed_sites(comp, d, tag):
    pids = d["products"][d["products"].origin_tag.fillna("").str.contains(tag)].product_id
    lines = d["lines"][["line_id", "site_id"]]
    ok = set()
    for pid in pids:
        banned = set(comp.forbidden[comp.forbidden.product_id == pid].line_id)
        ok |= set(lines[~lines.line_id.isin(banned)].site_id)
    return ok


def test_origin_rules_restrict_bottling():
    d = truth()
    comp = _compiled()
    zone = d["sites"].set_index("site_id").zone
    country = d["sites"].set_index("site_id").country
    assert {zone[s] for s in _allowed_sites(comp, d, "single_malt_scotch")} == {"Scotland"}
    assert {zone[s] for s in _allowed_sites(comp, d, "cognac")} == {"Cognac"}
    assert {country[s] for s in _allowed_sites(comp, d, "agave_100")} == {"MX"}
    # Irish whiskey: distillation in Ireland only, bottling anywhere (only liquid segregation applies)
    assert len({country[s] for s in _allowed_sites(comp, d, "irish_whiskey")}) > 3
    assert not (comp.forbidden.constraint_id == "C004").any()


def test_distillation_rule_broken_by_data_is_blocking():
    d = copy_of(truth())
    p = d["products"]
    pid = p[p.origin_tag.fillna("").str.contains("irish_whiskey")].product_id.iloc[0]
    p.loc[p.product_id == pid, "distillery_id"] = "DST_004"  # a US distillery
    comp = _compiled(d)
    hits = comp.findings[(comp.findings.constraint_id == "C004") & (comp.findings.key == pid)]
    assert len(hits) == 1 and hits.severity.iloc[0] == "blocking"


def test_french_sites_locked_open():
    d = truth()
    comp = _compiled()
    fr = set(d["sites"][(d["sites"].site_type == "bottling") & (d["sites"].country == "FR")].site_id)
    assert set(comp.locked_open) == fr and fr


def test_only_validated_constraints_are_applied():
    reg = load_register()
    proposed = Register([c.model_copy(update={"status": "proposed"}) if c.id == "C007" else c
                         for c in reg.constraints], [])
    comp = _compiled(register=proposed)
    assert comp.production_bounds[comp.production_bounds.constraint_id == "C007"].applied.eq(False).all()
    assert comp.options == {"greenfield": False, "copacking": False, "line_conversion": False}
    assert comp.limits == {"max_capex": None, "max_closures": None, "max_line_utilisation": 0.85}
    # validating C007 (as Andoni did on 2026-10-21) makes it apply, with a bound equal to the product's demand
    reg2 = Register([c.model_copy(update={"status": "validated"}) if c.id == "C007" else c
                     for c in reg.constraints], [])
    comp2 = _compiled(register=reg2)
    b = comp2.production_bounds[comp2.production_bounds.constraint_id == "C007"]
    demand = truth()["demand"].groupby("product_id").bottles.sum()
    assert b.applied.all() and abs(b.bottles.iloc[0] - demand["PRD_0136"]) < 1e-6


def test_capacity_check_flags_impossible_origin_rule():
    d = copy_of(truth())
    l = d["lines"]
    jarnac = d["sites"][d["sites"].zone == "Cognac"].site_id
    l.loc[l.site_id.isin(jarnac), "capacity_bottles"] = 1000  # Cognac region can no longer absorb cognac demand
    comp = _compiled(d)
    assert ((comp.findings.constraint_id == "C005") & (comp.findings.severity == "blocking")).any()


def test_unknown_liquid_type_blocks_the_product():
    d = copy_of(truth())
    d["products"].loc[d["products"].product_id == "PRD_0001", "liquid_type"] = pd.NA
    comp = _compiled(d)
    assert ((comp.findings.key == "PRD_0001") & (comp.findings.severity == "blocking")).any()


def test_min_site_volume_and_utilisation_cap_compiled():
    from backend.model.constraints import Constraint, Register
    d = truth()
    reg = Register([Constraint(id="U", type="max_line_utilisation", value=0.85, status="validated"),
                    Constraint(id="M", type="min_site_volume", scope={"country": "FR"}, min_share=0.5,
                               status="validated")], [])
    comp = compile_constraints(d, reg)
    assert comp.limits["max_line_utilisation"] == 0.85
    sb = comp.site_bounds.set_index("site_id")
    base = d["baseline_allocation"].groupby("site_id").bottles.sum()
    fr = d["sites"][(d["sites"].country == "FR") & (d["sites"].site_type == "bottling")].site_id
    assert set(sb.index) == set(fr)
    for sid in fr:
        assert sb.at[sid, "bottles"] == 0.5 * base[sid]
    assert not comp.is_blocking


def test_utilisation_value_must_be_a_share():
    import pytest
    from backend.model.constraints import Constraint
    with pytest.raises(Exception):
        Constraint(id="U", type="max_line_utilisation", value=1.5)
    with pytest.raises(Exception):
        Constraint(id="X", type="max_closures", value=-1)
