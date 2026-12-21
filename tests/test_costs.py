"""P3 tests: cost model on the clean truth (independent recomputation) and on messy data (no silent fill)."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from backend.ingestion.engine import run as ingest
from backend.ingestion.export import write_consolidated
from backend.model.costs import COMPONENTS, annualisation_factor, baseline_cost, haversine_km, unit_costs
from backend.model.io import load_consolidated
from tests._truth import ROUND1, copy_of, truth


def test_annualisation_factor():
    assert abs(annualisation_factor("linear", 0.08, 7) - 1 / 7) < 1e-12
    crf = 0.08 * 1.08 ** 7 / (1.08 ** 7 - 1)
    assert abs(annualisation_factor("crf", 0.08, 7) - crf) < 1e-12
    assert annualisation_factor("crf", 0.0, 5) == 0.2


def test_baseline_complete_and_additive_on_truth():
    b = baseline_cost(truth())
    assert b.by_site.complete.all()
    total = b.totals.set_index("component").eur_known_sites
    assert abs(total["TOTAL"] - sum(total[c] for c in COMPONENTS)) < 1
    assert abs(total["TOTAL"] - b.by_site.total_eur.sum()) < 1
    assert (b.totals.coverage_pct == 100).all()


def test_fixed_costs_match_inputs():
    d = truth()
    b = baseline_cost(d)
    s = d["sites"]
    assert abs(b.by_site.site_fixed.sum() - s[s.site_type == "bottling"].fixed_cost_eur.sum()) < 1
    assert abs(b.by_site.line_fixed.sum() - d["lines"].fixed_cost_eur.sum()) < 1


def test_dry_goods_recomputed_independently():
    d = truth()
    b = baseline_cost(d)
    dg = d["dry_goods_cost"].set_index(["region", "quality"])
    per = dg.glass_eur + dg.carton_eur + dg.closure_eur + dg.label_eur
    x = d["baseline_allocation"].merge(d["sites"][["site_id", "region"]], on="site_id") \
        .merge(d["products"][["product_id", "quality"]], on="product_id")
    expected = (x.bottles * [per[(r, q)] for r, q in zip(x.region, x.quality)]).sum()
    assert abs(b.by_site.dry_goods.sum() - expected) / expected < 1e-9


def test_variable_conversion_uses_complexity():
    d = truth()
    b = baseline_cost(d).by_product_site
    expected = b.bottles * b.site_variable_eur_per_bottle * b.complexity_coef
    assert np.allclose(b.variable_conversion, expected)
    p = d["products"]
    assert p[(p.quality == "Premium") & (p.liquid_type == "aged")].complexity_coef.min() == p.complexity_coef.max()


def test_fg_flows_cover_demand():
    d = truth()
    b = baseline_cost(d)
    assert abs(b.fg_flows.bottles.sum() - d["demand"].bottles.sum()) / d["demand"].bottles.sum() < 1e-9


def test_lanes_take_precedence_over_per_km_rates():
    d = truth()
    uc = unit_costs(d)
    lanes = d["transport_lanes"]
    m = uc.fg.merge(lanes, left_on=["site_id", "dc_id"], right_on=["origin_id", "dest_id"])
    assert len(m) == len(lanes) and m.from_lane.all()
    assert np.allclose(m.fg_eur_per_bottle, m.cost_per_unit)


def test_bulk_cost_formula():
    d = truth()
    uc = unit_costs(d)
    r = uc.bulk.iloc[0]
    p = d["products"].set_index("product_id").loc[r.product_id]
    s = d["sites"].set_index("site_id")
    km = haversine_km(s.lat[p.distillery_id], s.lon[p.distillery_id], s.lat[r.site_id], s.lon[r.site_id]) * 1.3
    rate = d["transport_rates"].set_index(["region", "flow_type"]).cost_per_km_per_unit[(s.region[r.site_id], "bulk")]
    assert abs(r.bulk_eur_per_bottle - km * rate * p.liters_per_bottle) < 1e-9


def test_fixed_cost_absorption():
    """The conversion cost per bottle falls when utilisation rises (fixed costs absorbed)."""
    curve = baseline_cost(truth()).absorption_curve
    for _, g in curve.groupby("site_id"):
        g = g.sort_values("utilisation")
        assert (np.diff(g.conversion_eur_per_bottle.values) < 0).all()


def test_missing_inputs_are_reported_not_filled():
    d = copy_of(truth())
    d["lines"].loc[d["lines"].line_id == "BTL_001_L1", "variable_conversion_cost_eur_per_bottle"] = np.nan
    # drop the dry goods costs of the region of a site that bottles volume today (other than BTL_001)
    vol = d["baseline_allocation"].groupby("site_id").bottles.sum().drop("BTL_001", errors="ignore")
    target = vol.idxmax()
    region = d["sites"].set_index("site_id").loc[target, "region"]
    d.tables["dry_goods_cost"] = d["dry_goods_cost"][d["dry_goods_cost"].region != region]
    uc = unit_costs(d)
    b = baseline_cost(d, uc)
    assert {"BTL_001_L1"} <= set(uc.gaps.key)
    assert any(k.startswith(f"{region}|") for k in uc.gaps.key)
    site = b.by_site.set_index("site_id")
    assert pd.isna(site.loc["BTL_001", "variable_conversion"]) and not site.loc["BTL_001", "complete"]
    assert pd.isna(site.loc[target, "dry_goods"])   # left empty, never partially summed or set to 0


def test_runs_on_messy_consolidated_data(tmp_path):
    """Round 1 (first, incomplete client delivery): some site costs are unknown and left empty."""
    xlsx = write_consolidated(ingest(exclude_deliveries=ROUND1), tmp_path / "round1.xlsx")
    b = baseline_cost(load_consolidated(xlsx))
    assert len(b.by_site) > 0
    assert (~b.by_site.complete).any()


def test_baseline_fg_flows_least_cost_vs_pro_rata():
    """Two sites of the same product, each close to one DC: least cost ships A → K1 and B → K2;
    pro rata splits each DC's demand half and half (and overstates today's transport cost)."""
    from types import SimpleNamespace

    from backend.model.costs import baseline_fg_flows
    base = pd.DataFrame(dict(product_id=["P", "P"], site_id=["A", "B"], bottles=[50.0, 50.0]))
    uc = SimpleNamespace(
        dc_demand=pd.DataFrame(dict(product_id=["P", "P"], dc_id=["K1", "K2"], bottles=[50.0, 50.0])),
        fg=pd.DataFrame(dict(site_id=["A", "A", "B", "B"], dc_id=["K1", "K2", "K1", "K2"],
                             fg_eur_per_bottle=[0.1, 1.0, 1.0, 0.1])))
    lc = baseline_fg_flows(base, uc, "least_cost").set_index(["site_id", "dc_id"]).bottles
    assert lc[("A", "K1")] == pytest.approx(50) and lc.get(("A", "K2"), 0) == pytest.approx(0)
    pr = baseline_fg_flows(base, uc, "pro_rata").set_index(["site_id", "dc_id"]).bottles
    assert pr[("A", "K2")] == pytest.approx(25)
    assert len(lc) == 4                                             # every lane listed, unused ones at 0
