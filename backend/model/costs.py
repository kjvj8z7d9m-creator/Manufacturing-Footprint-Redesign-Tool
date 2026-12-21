"""Cost model (P3): unit costs for the optimisation and the baseline (as-is) cost.

Cost components (annual, EUR)
- site fixed cost          sites.fixed_cost_eur, incurred if the site is open
- line fixed cost          lines.fixed_cost_eur, incurred if the line is active
- variable conversion      lines.variable_conversion_cost_eur_per_bottle × products.complexity_coef × bottles
- dry goods                dry_goods_cost[region of the bottling site, quality] × bottles
- bulk transport           distance(distillery → site) × bulk rate × litres per bottle × bottles
- finished goods transport lane cost, else distance(site → DC) × finished rate, × bottles

Fixed-cost absorption: the conversion cost per bottle of a site is
    (site fixed + Σ line fixed) / volume + average variable cost per bottle,
so it falls when utilisation rises. The optimisation captures this exactly because fixed costs are
paid once per open site / active line, whatever the volume.

Missing inputs are never filled here: affected costs stay empty and are reported in `gaps`.
The rules are listed in config/cost_model.yaml.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import yaml

from .io import Consolidated

ROOT = Path(__file__).resolve().parents[2]
COMPONENTS = ["site_fixed", "line_fixed", "variable_conversion", "dry_goods", "bulk_transport", "fg_transport"]


def load_cost_rules(path: Path | str = ROOT / "config" / "cost_model.yaml") -> dict:
    return yaml.safe_load(Path(path).read_text(encoding="utf-8"))


def parameters(data: Consolidated) -> dict:
    p = dict(zip(data["parameters"].key.astype(str), data["parameters"].value))
    num = lambda k, d: float(p[k]) if k in p and pd.notna(p[k]) and str(p[k]).strip() != "" else d
    return dict(wacc=num("wacc", 0.08), years=num("amortization_years", 7),
                method=str(p.get("annualization_method", "crf")), detour=num("road_detour_factor", 1.3))


def annualisation_factor(method: str, rate: float, years: float) -> float:
    """Share of a one-off amount counted each year."""
    if method == "linear" or rate == 0:
        return 1.0 / years
    return rate * (1 + rate) ** years / ((1 + rate) ** years - 1)


def haversine_km(lat1, lon1, lat2, lon2):
    lat1, lon1, lat2, lon2 = map(np.radians, (lat1, lon1, lat2, lon2))
    a = np.sin((lat2 - lat1) / 2) ** 2 + np.cos(lat1) * np.cos(lat2) * np.sin((lon2 - lon1) / 2) ** 2
    return 6371.0 * 2 * np.arcsin(np.sqrt(a))


@dataclass
class UnitCosts:
    """Everything the optimisation needs, per unit."""
    params: dict
    annualisation: float
    sites: pd.DataFrame          # bottling sites: site_id, fixed_cost_eur, closure_cost_eur, closure_annualised_eur, region…
    lines: pd.DataFrame          # line_id, site_id, liquid_type, capacity_bottles, fixed_cost_eur, variable_eur_per_bottle
    conversion: pd.DataFrame     # product_id, line_id, variable_conversion_eur_per_bottle (= line variable × complexity)
    dry_goods: pd.DataFrame      # product_id, site_id, dry_goods_eur_per_bottle
    bulk: pd.DataFrame           # product_id, site_id, km, bulk_eur_per_bottle
    fg: pd.DataFrame             # site_id, dc_id, km, fg_eur_per_bottle, from_lane
    dc_demand: pd.DataFrame      # product_id, dc_id, bottles
    gaps: pd.DataFrame           # component, key, message


def unit_costs(data: Consolidated) -> UnitCosts:
    prm = parameters(data)
    A = annualisation_factor(prm["method"], prm["wacc"], prm["years"])
    s = data["sites"]
    btl = s[(s.site_type == "bottling") & s.is_active.fillna(True).astype(bool)].copy()
    btl["closure_annualised_eur"] = btl.closure_cost_eur * A
    lines = data["lines"][data["lines"].is_active.fillna(True).astype(bool)]
    lines = lines[lines.site_id.isin(btl.site_id)].rename(
        columns={"variable_conversion_cost_eur_per_bottle": "variable_eur_per_bottle"})
    lines = lines[["line_id", "site_id", "liquid_type", "capacity_bottles", "fixed_cost_eur", "variable_eur_per_bottle"]]
    prods = data["products"]
    gaps = []

    def gap(component, key, message):
        gaps.append(dict(component=component, key=key, message=message))

    # variable conversion per (product, line)
    conv = prods[["product_id", "complexity_coef", "liquid_type"]].merge(
        lines[["line_id", "site_id", "liquid_type", "variable_eur_per_bottle"]], on="liquid_type", how="inner")
    conv["variable_conversion_eur_per_bottle"] = conv.variable_eur_per_bottle * conv.complexity_coef
    conv = conv[["product_id", "line_id", "site_id", "variable_conversion_eur_per_bottle"]]
    for lid in lines.line_id[lines.variable_eur_per_bottle.isna()]:
        gap("variable_conversion", lid, "variable conversion cost of the line missing")
    for pid in prods.product_id[prods.complexity_coef.isna()]:
        gap("variable_conversion", pid, "complexity coefficient of the product missing")

    # dry goods per (product, site)
    dg = data["dry_goods_cost"].copy()
    dg["dry_goods_eur_per_bottle"] = dg[["glass_eur", "carton_eur", "closure_eur", "label_eur"]].sum(axis=1, min_count=4)
    pdg = prods[["product_id", "quality"]].merge(btl[["site_id", "region"]], how="cross")
    pdg = pdg.merge(dg[["region", "quality", "dry_goods_eur_per_bottle"]], on=["region", "quality"], how="left")
    for (reg, q), _ in pdg[pdg.dry_goods_eur_per_bottle.isna()].groupby(["region", "quality"]):
        gap("dry_goods", f"{reg}|{q}", "dry goods cost missing for the region and quality")
    dry_goods = pdg[["product_id", "site_id", "dry_goods_eur_per_bottle"]]

    # bulk transport per (product, site)
    rates = data["transport_rates"].set_index(["region", "flow_type"]).cost_per_km_per_unit
    dist = s.set_index("site_id")[["lat", "lon"]]
    b = prods[["product_id", "distillery_id", "liters_per_bottle"]].merge(btl[["site_id", "region", "lat", "lon"]],
                                                                         how="cross")
    d_lat = b.distillery_id.map(dist.lat)
    d_lon = b.distillery_id.map(dist.lon)
    b["km"] = haversine_km(d_lat, d_lon, b.lat, b.lon) * prm["detour"]
    b["rate"] = [rates.get((r, "bulk"), np.nan) for r in b.region]
    b["bulk_eur_per_bottle"] = b.km * b.rate * b.liters_per_bottle
    for reg in sorted(b.region[b.rate.isna()].unique()):
        gap("bulk_transport", f"{reg}|bulk", "bulk transport rate missing for the region")
    for pid in sorted(b.product_id[b.liters_per_bottle.isna()].unique()):
        gap("bulk_transport", pid, "litres per bottle missing")
    bulk = b[["product_id", "site_id", "km", "bulk_eur_per_bottle"]]

    # finished goods per (site, DC)
    dcs = s[s.site_type == "dc"][["site_id", "lat", "lon"]].rename(columns={"site_id": "dc_id", "lat": "dlat",
                                                                            "lon": "dlon"})
    fg = btl[["site_id", "region", "lat", "lon"]].merge(dcs, how="cross")
    fg["km"] = haversine_km(fg.lat, fg.lon, fg.dlat, fg.dlon) * prm["detour"]
    fg["rate"] = [rates.get((r, "finished"), np.nan) for r in fg.region]
    fg["fg_eur_per_bottle"] = fg.km * fg.rate
    lanes = data["transport_lanes"]
    lanes = lanes[lanes.flow_type == "finished"].set_index(["origin_id", "dest_id"]).cost_per_unit
    lane_cost = [lanes.get((a, k), np.nan) for a, k in zip(fg.site_id, fg.dc_id)]
    fg["from_lane"] = pd.notna(lane_cost)
    fg.loc[fg.from_lane, "fg_eur_per_bottle"] = np.array(lane_cost, dtype=float)[fg.from_lane.values]
    for reg in sorted(fg.region[fg.rate.isna()].unique()):
        gap("fg_transport", f"{reg}|finished", "finished goods transport rate missing for the region (lanes still used)")
    fg = fg[["site_id", "dc_id", "km", "fg_eur_per_bottle", "from_lane"]]

    # demand by DC
    dd = data["demand"].merge(data["markets"][["market_id", "dc_id"]], on="market_id", how="left")
    for mkt in sorted(dd.market_id[dd.dc_id.isna()].unique()):
        gap("fg_transport", mkt, "market without distribution centre")
    dc_demand = dd.groupby(["product_id", "dc_id"], as_index=False).bottles.sum(min_count=1)

    for sid in btl.site_id[btl.fixed_cost_eur.isna()]:
        gap("site_fixed", sid, "site fixed cost missing")
    for lid in lines.line_id[lines.fixed_cost_eur.isna()]:
        gap("line_fixed", lid, "line fixed cost missing")
    for sid in btl.site_id[btl.closure_cost_eur.isna()]:
        gap("closure", sid, "closure cost missing")

    return UnitCosts(prm, A, btl, lines, conv, dry_goods, bulk, fg, dc_demand,
                     pd.DataFrame(gaps, columns=["component", "key", "message"]).drop_duplicates())


# --------------------------------------------------------------------------- #
# Distribution centres as a decision layer (optional, step 5)
# --------------------------------------------------------------------------- #
@dataclass
class DcNetwork:
    """What the optimisation needs to open / close DCs and re-assign markets to DCs."""
    dcs: pd.DataFrame            # dc_id, name, region, lat, lon, fixed_cost_eur, closure_cost_eur, closure_annualised_eur
    last_mile: pd.DataFrame      # market_id, dc_id, km, eur_per_bottle, current (bool) — candidate assignments
    market_demand: pd.DataFrame  # product_id, market_id, bottles
    gaps: pd.DataFrame           # component, key, message


def dc_network(data: Consolidated, uc: UnitCosts, candidates_per_market: int = 3) -> DcNetwork:
    """Candidate market → DC assignments (today's DC + the `candidates_per_market` nearest DCs) and their cost.

    Last-mile cost per bottle = road distance DC → market (country point of the country master, straight line ×
    road_detour_factor) × finished-goods rate of the DC's region, unless a finished lane DC → market exists.
    DC fixed and closure costs come from the sites table. Nothing is filled: missing inputs are listed in `gaps`."""
    from backend.ingestion.normalize import countries

    prm, A = uc.params, uc.annualisation
    gaps: list[dict] = []
    s = data["sites"]
    dcs = s[(s.site_type == "dc") & s.is_active.fillna(True).astype(bool)][
        ["site_id", "name", "region", "lat", "lon", "fixed_cost_eur", "closure_cost_eur"]].rename(
        columns={"site_id": "dc_id"}).reset_index(drop=True)
    dcs["closure_annualised_eur"] = dcs.closure_cost_eur * A
    for c in ("fixed_cost_eur", "closure_cost_eur"):
        for k in dcs.dc_id[dcs[c].isna()]:
            gaps.append(dict(component="dc", key=k, message=f"DC {c} missing"))
    cty = countries().set_index("iso2")
    mk = data["markets"][["market_id", "country", "dc_id"]].copy()
    mk["mlat"] = mk.country.map(cty.lat).astype(float)
    mk["mlon"] = mk.country.map(cty.lon).astype(float)
    for m in mk.market_id[mk.mlat.isna()]:
        gaps.append(dict(component="last_mile", key=m, message="market country not in the country master"))
    mk = mk[mk.mlat.notna()]
    pairs = mk.merge(dcs[["dc_id", "region", "lat", "lon"]].rename(columns={"dc_id": "cand"}), how="cross")
    pairs["km"] = haversine_km(pairs.mlat, pairs.mlon, pairs.lat, pairs.lon) * prm["detour"]
    pairs["current"] = pairs.cand == pairs.dc_id
    pairs["rank"] = pairs.groupby("market_id").km.rank(method="first")
    pairs = pairs[pairs.current | (pairs["rank"] <= candidates_per_market)]
    rates = {(r.region, r.flow_type): r.cost_per_km_per_unit for _, r in data["transport_rates"].iterrows()}
    pairs["rate"] = [rates.get((r, "finished"), np.nan) for r in pairs.region]
    pairs["eur_per_bottle"] = pairs.km * pairs.rate
    lanes = data["transport_lanes"]
    lanes = lanes[lanes.flow_type == "finished"].set_index(["origin_id", "dest_id"]).cost_per_unit
    lane = [lanes.get((k, m), np.nan) for k, m in zip(pairs.cand, pairs.market_id)]
    has_lane = pd.notna(lane)
    pairs.loc[has_lane, "eur_per_bottle"] = np.array(lane, dtype=float)[has_lane]
    for reg in sorted(pairs.region[pairs.eur_per_bottle.isna()].unique()):
        gaps.append(dict(component="last_mile", key=f"{reg}|finished", message="finished rate missing for a DC region"))
    last_mile = pairs.rename(columns={"cand": "dc_id_cand"})[["market_id", "dc_id_cand", "km", "eur_per_bottle",
                                                               "current"]].rename(columns={"dc_id_cand": "dc_id"})
    md = data["demand"][data["demand"].bottles.notna() & (data["demand"].bottles > 0)]
    md = md.groupby(["product_id", "market_id"], as_index=False).bottles.sum()
    return DcNetwork(dcs, last_mile.reset_index(drop=True), md,
                     pd.DataFrame(gaps, columns=["component", "key", "message"]).drop_duplicates())


# --------------------------------------------------------------------------- #
# Baseline
# --------------------------------------------------------------------------- #
@dataclass
class Baseline:
    by_site: pd.DataFrame        # one row per site: components, volume, capacity, utilisation, unit costs
    by_product_site: pd.DataFrame
    fg_flows: pd.DataFrame       # product_id, site_id, dc_id, bottles, fg_eur
    totals: pd.DataFrame         # component, eur, coverage_pct
    absorption_curve: pd.DataFrame


def baseline_fg_flows(base: pd.DataFrame, uc: UnitCosts, method: str = "least_cost") -> pd.DataFrame:
    """Site → DC flows of today's footprint, when the client does not give them.

    least_cost  each product's DC demand is served from its current bottling sites at the lowest finished-goods
                cost, each site shipping what it bottles today (a small transportation problem per product,
                scaled when baseline volume ≠ demand). A product with an unknown lane cost falls back to pro_rata,
                so the unknown cost stays visible (never a partial sum).
    pro_rata    each product's DC demand is split across its sites in proportion to their baseline volumes.
    Returns product_id, site_id, dc_id, bottles, fg_eur_per_bottle."""
    if method not in ("least_cost", "pro_rata"):
        raise ValueError(f"baseline_fg_flow_method must be least_cost or pro_rata, not {method!r}")
    from scipy.optimize import linprog

    share = base.copy()
    share["share"] = share.bottles / share.groupby("product_id").bottles.transform("sum")
    flows = share[["product_id", "site_id", "share"]].merge(uc.dc_demand, on="product_id", how="inner")
    flows["bottles"] = flows.share * flows.bottles
    flows = flows.merge(uc.fg[["site_id", "dc_id", "fg_eur_per_bottle"]], on=["site_id", "dc_id"], how="left")
    if method == "pro_rata":
        return flows.drop(columns="share")
    out = []
    for _pid, g in flows.groupby("product_id", sort=False):
        sites = g.drop_duplicates("site_id")[["site_id", "share"]]
        dcs = g.groupby("dc_id").bottles.sum()
        if len(sites) == 1 or g.fg_eur_per_bottle.isna().any() or dcs.sum() <= 0:
            out.append(g)
            continue
        total = float(dcs.sum())
        supply = dict(zip(sites.site_id, sites.share * total))
        keys = list(zip(g.site_id, g.dc_id))
        cost = g.fg_eur_per_bottle.to_numpy()
        s_ids, k_ids = list(supply), list(dcs.index)
        a_eq = np.zeros((len(s_ids) + len(k_ids), len(keys)))
        for j, (s, k) in enumerate(keys):
            a_eq[s_ids.index(s), j] = 1.0
            a_eq[len(s_ids) + k_ids.index(k), j] = 1.0
        b_eq = np.array([supply[s] for s in s_ids] + [float(dcs[k]) for k in k_ids])
        res = linprog(cost, A_eq=a_eq, b_eq=b_eq, bounds=(0, None), method="highs")
        if not res.success:
            out.append(g)
            continue
        out.append(g.assign(bottles=res.x))
    return pd.concat(out, ignore_index=True).drop(columns="share") if out else flows.drop(columns="share")


def baseline_cost(data: Consolidated, uc: UnitCosts | None = None, grid: list[float] | None = None) -> Baseline:
    uc = uc or unit_costs(data)
    grid = grid or load_cost_rules().get("utilisation_grid", [0.3, 0.5, 0.7, 0.9, 1.0])
    prods = data["products"].set_index("product_id")
    base = data["baseline_allocation"][data["baseline_allocation"].site_id.isin(uc.sites.site_id)].copy()
    base = base[base.bottles.notna()]

    # variable conversion: capacity-weighted average variable cost of the site's lines of the right liquid type
    ln = uc.lines.copy()
    ln["w"] = ln.capacity_bottles
    avg_var = (ln.assign(x=ln.variable_eur_per_bottle * ln.w)
               .groupby(["site_id", "liquid_type"]).agg(x=("x", lambda v: v.sum(min_count=len(v))), w=("w", "sum")))
    avg_var = (avg_var.x / avg_var.w).rename("site_variable_eur_per_bottle")
    base["liquid_type"] = base.product_id.map(prods.liquid_type)
    base["complexity_coef"] = base.product_id.map(prods.complexity_coef)
    base["quality"] = base.product_id.map(prods.quality)
    base = base.join(avg_var, on=["site_id", "liquid_type"])
    base["variable_conversion"] = base.bottles * base.site_variable_eur_per_bottle * base.complexity_coef
    base = base.merge(uc.dry_goods, on=["product_id", "site_id"], how="left")
    base["dry_goods"] = base.bottles * base.dry_goods_eur_per_bottle
    base = base.merge(uc.bulk[["product_id", "site_id", "bulk_eur_per_bottle"]], on=["product_id", "site_id"], how="left")
    base["bulk_transport"] = base.bottles * base.bulk_eur_per_bottle

    # finished goods: each product's DC demand served from its current sites (rule baseline_fg_flows)
    method = load_cost_rules().get("baseline_fg_flow_method", "least_cost")
    flows = baseline_fg_flows(base[["product_id", "site_id", "bottles"]], uc, method)
    flows["fg_eur"] = flows.bottles * flows.fg_eur_per_bottle
    fg_ps = flows.groupby(["product_id", "site_id"]).fg_eur.sum(min_count=1).rename("fg_transport")
    base = base.join(fg_ps, on=["product_id", "site_id"])

    var_cols = ["variable_conversion", "dry_goods", "bulk_transport", "fg_transport"]
    # a site component is unknown as soon as one of its products has an unknown cost (never a partial sum)
    site = base.groupby("site_id").agg(volume_bottles=("bottles", "sum"),
                                       **{c: (c, lambda v: v.sum(min_count=len(v))) for c in var_cols})
    site = uc.sites[["site_id", "name", "country", "region", "zone", "fixed_cost_eur"]].rename(
        columns={"fixed_cost_eur": "site_fixed"}).set_index("site_id").join(site)
    lf = uc.lines.groupby("site_id").agg(line_fixed=("fixed_cost_eur", lambda v: v.sum(min_count=len(v))),
                                         capacity_bottles=("capacity_bottles", lambda v: v.sum(min_count=len(v))),
                                         lines=("line_id", "count"))
    site = site.join(lf)
    idle = site.volume_bottles.isna() | (site.volume_bottles == 0)
    site.loc[idle, var_cols] = 0.0          # no volume → no variable cost (fixed costs remain)
    site["volume_bottles"] = site.volume_bottles.fillna(0)
    site["utilisation"] = site.volume_bottles / site.capacity_bottles
    site["fixed_total"] = site.site_fixed + site.line_fixed
    vol = site.volume_bottles.replace(0, np.nan)
    site["fixed_eur_per_bottle"] = site.fixed_total / vol
    site["variable_conversion_eur_per_bottle"] = site.variable_conversion / vol
    site["conversion_eur_per_bottle"] = site.fixed_eur_per_bottle + site.variable_conversion_eur_per_bottle
    site["total_eur"] = site[COMPONENTS].sum(axis=1, min_count=len(COMPONENTS))
    site["complete"] = site[COMPONENTS].notna().all(axis=1)
    site = site.reset_index()

    totals: list[dict[str, Any]] = []
    for c in COMPONENTS:
        known = site[c].notna()
        cov_basis = site.volume_bottles if c not in ("site_fixed", "line_fixed") else pd.Series(1.0, index=site.index)
        totals.append(dict(component=c, eur_known_sites=float(site[c].sum()),
                           coverage_pct=round(100 * float(cov_basis[known].sum() / max(cov_basis.sum(), 1e-9)), 1)))
    totals.append(dict(component="TOTAL", eur_known_sites=float(sum(t["eur_known_sites"] for t in totals)),
                       coverage_pct=round(100 * float(site.complete.mean()), 1)))

    # absorption curve at the current product mix of each site
    # (idle site: no current mix → capacity-weighted line variable cost, complexity 1)
    line_avg = (ln.assign(x=ln.variable_eur_per_bottle * ln.w).groupby("site_id")
                .agg(x=("x", lambda v: v.sum(min_count=len(v))), w=("w", "sum")))
    site["variable_for_curve"] = site.variable_conversion_eur_per_bottle.fillna(
        site.site_id.map(line_avg.x / line_avg.w))
    curve = []
    for _, r in site.iterrows():
        for u in grid:
            v = u * r.capacity_bottles if pd.notna(r.capacity_bottles) else np.nan
            curve.append(dict(site_id=r.site_id, utilisation=u, volume_bottles=v,
                              fixed_eur_per_bottle=r.fixed_total / v if v else np.nan,
                              variable_eur_per_bottle=r.variable_for_curve))
    curve = pd.DataFrame(curve)
    curve["conversion_eur_per_bottle"] = curve.fixed_eur_per_bottle + curve.variable_eur_per_bottle

    keep = ["product_id", "site_id", "bottles", "liquid_type", "quality", "complexity_coef",
            "site_variable_eur_per_bottle", "variable_conversion", "dry_goods", "bulk_transport", "fg_transport"]
    return Baseline(site, base[keep], flows[["product_id", "site_id", "dc_id", "bottles", "fg_eur"]],
                    pd.DataFrame(totals), curve)
