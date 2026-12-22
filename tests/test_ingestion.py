"""P1 tests: ingestion must recover the truth from the "messy" files.

Data is regenerated (deterministically) then ingested once for all tests.
Every defect injected by the generator (data/truth/_pollution_manifest.json) must be
either corrected or flagged — never absorbed silently.
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import pandas as pd
import yaml

from backend.ingestion.engine import run
from backend.model.schemas import TABLES
from demo_data_generator.messy import generate
from tests._truth import DATA, ROUND1

ROOT = Path(__file__).resolve().parents[1]
TOL = 0.005


@lru_cache
def ctx():
    manifest = generate()
    res = run(exclude_deliveries=ROUND1)
    truth = {n: pd.read_csv(DATA / "_system" / "demo_truth" / f"{n}.csv", keep_default_na=False, na_values=[""])
             for n in TABLES}
    return res, truth, manifest


def _keys(rows):
    return {tuple(r) for r in rows}


def _unreliable_lpb(manifest):
    """Products whose bottle size is unknown: their case / hl conversions use the fallback."""
    ref = manifest["product_master"]
    return set(ref["absent_products"]) | set(ref["blank_liters_per_bottle"])


# --------------------------------------------------------------------------- #
def test_all_tables_present_with_unique_keys():
    res, _, _ = ctx()
    for name, spec in TABLES.items():
        df = res.tables[name]
        assert len(df) > 0, name
        assert not df.duplicated(list(spec.key)).any(), f"duplicate keys in {name}"
        assert {"source", "comment"} <= set(df.columns)


def test_site_alias_table_resolves_internal_code():
    res, truth, man = ctx()
    assert not (res.issues.kind == "site_unresolved").any()
    alias_site = man["pnl"]["unresolvable_alias"]["PTH"]
    lin = res.lineage[(res.lineage.source_id == "raw_pnl") & (res.lineage.key == alias_site)]
    if alias_site not in man["pnl"]["missing_sites"]:
        assert len(lin) == 1


def test_without_alias_table_the_code_is_flagged(tmp_path=None):
    tmp = Path(DATA / "_tmp_mapping.yaml")
    mapping = yaml.safe_load((ROOT / "config" / "mapping.yaml").read_text(encoding="utf-8"))
    mapping["paths"]["site_aliases"] = "config/__does_not_exist__.csv"
    tmp.write_text(yaml.safe_dump(mapping), encoding="utf-8")
    try:
        ctx()
        res = run(tmp, exclude_deliveries=ROUND1)
    finally:
        tmp.unlink()
    assert set(res.issues[res.issues.kind == "site_unresolved"].value) == {"PTH"}


def test_countries_resolved_including_namibia():
    res, truth, man = ctx()
    assert set(res.issues[res.issues.kind == "country_unresolved"].value) == set(man["sales"]["unknown_countries"])
    assert "MKT_NA" in set(res.tables["demand"].market_id)


def test_demand_recovered():
    res, truth, man = ctx()
    skip = _keys(man["sales"]["missing_volume"])
    bad_lpb = _unreliable_lpb(man)
    m = truth["demand"].merge(res.tables["demand"], on=["product_id", "market_id"], how="left", suffixes=("_t", "_c"))
    assert m.bottles_c.notna().sum() >= len(m) - len(skip)
    ok = m[~m.apply(lambda r: (r.product_id, r.market_id) in skip or r.product_id in bad_lpb, axis=1)]
    rel = (ok.bottles_c - ok.bottles_t).abs() / ok.bottles_t
    assert (rel <= TOL).all(), ok[rel > TOL].head()


def test_baseline_volumes_recovered():
    res, truth, man = ctx()
    skip = _keys(man["volumes"]["missing_volume"])
    bad_lpb = _unreliable_lpb(man)
    m = truth["baseline_allocation"].merge(res.tables["baseline_allocation"], on=["product_id", "site_id"],
                                           how="left", suffixes=("_t", "_c"))
    assert m.bottles_c.notna().sum() == len(m) - len(skip)
    ok = m[~m.apply(lambda r: (r.product_id, r.site_id) in skip or r.product_id in bad_lpb, axis=1)]
    rel = (ok.bottles_c - ok.bottles_t).abs() / ok.bottles_t
    assert (rel <= TOL).all(), ok[rel > TOL].head()


def test_default_bottle_size_conversions_flagged():
    res, _, man = ctx()
    flagged = set(res.issues[res.issues.kind == "default_bottle_size_used"].key)
    assert flagged <= _unreliable_lpb(man)
    assert flagged, "products without a bottle size must be flagged"


def test_duplicates_and_totals_removed_and_traced():
    res, _, man = ctx()
    k = res.issues.kind.value_counts()
    assert k.get("exact_duplicate_removed", 0) == len(man["volumes"]["exact_duplicates"])
    assert k.get("total_row_removed", 0) == man["volumes"]["total_rows"] + man["sales"]["subtotal_rows"]


def test_pnl_keur_and_negative_sign():
    res, truth, man = ctx()
    s = res.tables["sites"].set_index("site_id").fixed_cost_eur
    t = truth["sites"].set_index("site_id").fixed_cost_eur
    raw_ids = set(res.lineage[(res.lineage.source_id == "raw_pnl") & (res.lineage.field == "fixed_cost_eur")].key)
    assert len(raw_ids) == 35 - len(man["pnl"]["missing_sites"])
    for sid in raw_ids:
        assert abs(s[sid] - t[sid]) / t[sid] < 0.001, sid
    assert (res.issues.kind == "negative_value_flipped").sum() > 0


def test_template_conflicts_detected():
    res, _, man = ctx()
    found = _keys(res.conflicts[["table", "key", "field"]].values.tolist())
    raw_present = _keys(res.lineage[res.lineage.source_type == "client_raw"][["table", "key", "field"]].values.tolist())
    expected = {tuple(c) for c in man["template"]["conflicts"]}
    detectable = {c for c in expected if c in raw_present}  # the client also provided the value
    assert detectable, "the test data must contain detectable conflicts"
    assert detectable <= found


def test_transport_rates_converted_to_liters():
    res, truth, man = ctx()
    c = res.tables["transport_rates"].set_index(["region", "flow_type"]).cost_per_km_per_unit
    t = truth["transport_rates"].set_index(["region", "flow_type"]).cost_per_km_per_unit
    for key in c.index.intersection(t.index):
        assert abs(c[key] - t[key]) <= 1e-9 + 1e-3 * t[key], key


def test_line_capacities():
    res, truth, man = ctx()
    c = res.tables["lines"].set_index("line_id").capacity_bottles
    t = truth["lines"].set_index("line_id").capacity_bottles
    assert set(c.index) == set(t.index)
    rel = ((c - t).abs() / t).dropna()
    assert (rel <= 0.01).all(), rel[rel > 0.01]  # speed rounded to the bottle per hour


def test_every_value_has_an_origin():
    res, _, _ = ctx()
    lin = res.lineage.groupby("table").size()
    for name, spec in TABLES.items():
        df = res.tables[name]
        value_fields = [f for f in spec.fields if f not in spec.key]
        n_values = int(df[value_fields].notna().sum().sum())
        assert lin.get(name, 0) == n_values, name


def test_assumptions_traced():
    res, _, _ = ctx()
    p = res.tables["products"]
    # complexity = quality × maturation: computable exactly when both are known
    assert (p.complexity_coef.isna() == (p.quality.isna() | p.liquid_type.isna())).all()
    aged_premium = p[(p.quality == "Premium") & (p.liquid_type == "aged")].complexity_coef
    assert (aged_premium == p.complexity_coef.max()).all()
    lin = res.lineage[(res.lineage.table == "products") & (res.lineage.field == "complexity_coef")]
    assert (lin.source_type == "assumption").all()
    assert (p.source.isin(["mixed", "assumption", "client_raw", "template"])).all()
