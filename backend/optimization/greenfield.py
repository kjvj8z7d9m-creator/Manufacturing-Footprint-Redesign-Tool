"""Greenfield bottling sites in the network optimisation (backlog step 12, run option `greenfield`).

Candidates come from the generic benchmark database (backend/location, `greenfield_candidates`): the tool generates
them, nobody types them in. To keep the model solvable, the best candidate of each region is kept (lowest cost per
bottle at full module use), up to `greenfield.max_candidates` (config/optimisation.yaml), each with up to
`greenfield.max_modules` modules per liquid type.

Each candidate becomes, in the network model:
- a site `GF_<location_id>` that is closed today (o = 0 in the baseline), with the recurring overhead as fixed cost;
- `max_modules` pseudo-lines per liquid type (clear, aged), each one module of capacity, no recurring fixed cost
  (labour and energy are a cost per bottle);
- product × module pairs: variable cost = benchmark labour + energy per bottle × product complexity; dry goods of the
  candidate's region (consolidated data); bulk distillery → candidate and finished goods candidate → DC from the
  benchmark logistics rates (road, sea beyond the threshold);
- one-off capex (site + each module built), annualised, in the cost component `greenfield_capex_annualised`.

Conservative simplification (validated 2026-12-22): products under an applied rule of origin with a bottling zone
(`origin_rule` + `bottle_in`) are never allowed on a greenfield site. Other site-scoped rules (forbid_product_site by
country / region) are not evaluated for candidates. Nothing is filled: a candidate with a missing input is left out
and listed on the run's GREENFIELD sheet (candidates left out never block the run).
"""
from __future__ import annotations

from dataclasses import replace

import numpy as np
import pandas as pd

from backend.model.costs import UnitCosts, haversine_km
from backend.model.io import Consolidated

from .model import Instance

GF_PREFIX = "GF_"


def _origin_restricted_products(data: Consolidated, comp) -> set[str]:
    tags: set[str] = set()
    for c in comp.register.constraints:
        if c.is_applied and c.type == "origin_rule" and c.bottle_in:
            v = c.scope.get("origin_tag", [])
            tags |= set([v] if isinstance(v, str) else v)
    p = data["products"]
    hit = p.origin_tag.fillna("").astype(str).apply(lambda s: bool(tags & {t for t in s.split(";") if t}))
    return set(p.product_id[hit])


def add_greenfield(inst: Instance, data: Consolidated, uc: UnitCosts, comp, cfg: dict,
                   max_greenfields: int | None = None) -> Instance:
    from backend.location.benchmarks import load_benchmarks
    from backend.location.cog import _rate, greenfield_candidates, unit_transport_cost

    gcfg = cfg.get("greenfield", {}) or {}
    n_max, mod_max = int(gcfg.get("max_candidates", 8)), int(gcfg.get("max_modules", 4))
    excl: list[dict] = []
    bench = load_benchmarks()
    cand = greenfield_candidates(bench, "bottling", annualisation=uc.annualisation)
    for r in cand.attrs.get("exclusions", pd.DataFrame()).itertuples():
        excl.append(dict(item="greenfield candidate", key=r.location_id, reason=r.reason))
    if cand.empty:
        raise ValueError("no complete greenfield candidate in the benchmark database")
    cand = cand.assign(unit=cand.variable_cost_eur_per_bottle
                       + cand.annual_module_fixed_cost_eur / cand.module_capacity_bottles)
    cand = cand.sort_values(["unit", "location_id"]).groupby("region", sort=False).head(1).head(n_max)

    products = data["products"].set_index("product_id")
    dg = data["dry_goods_cost"].copy()
    dg["eur"] = dg[["glass_eur", "carton_eur", "closure_eur", "label_eur"]].sum(axis=1, min_count=4)
    dg = dg.set_index(["region", "quality"]).eur
    sites_all = data["sites"].set_index("site_id")
    restricted = _origin_restricted_products(data, comp)
    demand_products = set(inst.demand.product_id)
    A = uc.annualisation

    new_sites, new_lines, new_pairs, new_fg, meta = [], [], [], [], []
    dcs = sites_all[sites_all.site_type == "dc"][["lat", "lon"]]
    for c in cand.itertuples():
        sid = f"{GF_PREFIX}{c.location_id}"
        fin, bulk = _rate(bench, c.region, "finished"), _rate(bench, c.region, "bulk")
        if fin is None or bulk is None:
            excl.append(dict(item="greenfield candidate", key=c.location_id, reason="benchmark logistics rate missing"))
            continue
        recurring_fixed = float(c.annual_site_fixed_cost_eur) - A * float(c.site_capex_eur)
        new_sites.append(dict(site_id=sid, fixed_cost_eur=recurring_fixed, closure_cost_eur=0.0,
                              closure_annualised_eur=0.0, locked_open=False, forced_closed=False))
        meta.append(dict(site_id=sid, location_id=c.location_id, name=f"Greenfield {c.city}", city=c.city,
                         country=c.country, region=c.region, lat=c.lat, lon=c.lon,
                         site_capex_eur=float(c.site_capex_eur), capex_per_module_eur=float(c.capex_per_module_eur),
                         module_capacity_bottles=float(c.module_capacity_bottles),
                         lead_time_months=c.lead_time_months, source=c.source, confidence=c.confidence))
        # finished goods candidate → DC (benchmark road / sea rates)
        km = haversine_km(c.lat, c.lon, dcs.lat.to_numpy(), dcs.lon.to_numpy())
        for k, cost in zip(dcs.index, unit_transport_cost(km, fin), strict=True):
            new_fg.append(dict(site_id=sid, dc_id=k, fg_eur_per_bottle=float(cost)))
        mods = min(int(c.max_modules), mod_max)
        for lt in ("clear", "aged"):
            prods = products[(products.liquid_type == lt) & products.index.isin(demand_products)]
            prods = prods[~prods.index.isin(restricted)]
            for k in range(1, mods + 1):
                lid = f"{sid}_{lt}_{k}"
                new_lines.append(dict(line_id=lid, site_id=sid, liquid_type=lt,
                                      capacity_bottles=float(c.module_capacity_bottles), fixed_cost_eur=0.0))
                for pid, p in prods.iterrows():
                    d = sites_all.loc[p.distillery_id] if p.distillery_id in sites_all.index else None
                    if d is None or pd.isna(p.liters_per_bottle) or pd.isna(p.complexity_coef):
                        continue
                    dgc = dg.get((c.region, p.quality), np.nan)
                    if pd.isna(dgc):
                        continue
                    b_km = haversine_km(d.lat, d.lon, c.lat, c.lon)
                    new_pairs.append(dict(
                        product_id=pid, line_id=lid, site_id=sid,
                        variable_conversion=float(c.variable_cost_eur_per_bottle) * float(p.complexity_coef),
                        dry_goods=float(dgc),
                        bulk=float(unit_transport_cost([b_km], bulk)[0]) * float(p.liters_per_bottle),
                        allowed=True))
    if not new_sites:
        raise ValueError("no greenfield candidate could be costed (see exclusions)")
    gmeta = pd.DataFrame(meta)
    missing_dg = sorted({m["region"] for m in meta} - {r for r, _ in dg.index})
    for reg in missing_dg:
        excl.append(dict(item="greenfield candidate", key=reg, reason="dry goods cost missing for the region: "
                                                                     "candidate kept without products"))
    limits = dict(inst.limits)
    if max_greenfields is not None:
        limits["max_greenfields"] = max_greenfields
    pairs = pd.concat([inst.pairs, pd.DataFrame(new_pairs)], ignore_index=True)
    return replace(
        inst,
        sites=pd.concat([inst.sites, pd.DataFrame(new_sites)], ignore_index=True),
        lines=pd.concat([inst.lines, pd.DataFrame(new_lines)], ignore_index=True),
        pairs=pairs, fg=pd.concat([inst.fg, pd.DataFrame(new_fg)], ignore_index=True),
        greenfield=gmeta, greenfield_notes=pd.DataFrame(excl, columns=["item", "key", "reason"]), limits=limits,
        options={**inst.options, "greenfield": True})
