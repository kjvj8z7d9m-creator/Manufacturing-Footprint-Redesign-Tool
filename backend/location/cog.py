"""Center of Gravity (step 11): an "ideal footprint" from market demand and the generic benchmark database.

Full-cost facility location (capacitated, modular), Pyomo + HiGHS, deterministic settings. It decides the
NUMBER, LOCATION and SIZE of sites by trading transport (distance to demand) against site fixed costs,
annualised capex, labour and energy — all from benchmarks, none from the client's cost data.

Sets
    J  candidate locations: one per row of the benchmark `locations` table with complete benchmarks
    G  demand groups: market country (× product category, × source distillery when inbound bulk is on)
Variables
    open[j] ∈ {0,1}         site j is opened
    modules[j] ∈ ℕ           capacity modules (e.g. lines) installed at j
    flow[j,g] ≥ 0            bottles (in millions, for numerics) of group g supplied from j
Constraints
    demand        Σ_j flow[j,g] = d[g]
    link          flow[j,g] ≤ d[g] · open[j]                      (strong form of "only from an open site")
    capacity      Σ_g flow[j,g] ≤ ū · K · modules[j]               (K = module capacity, ū = max_utilisation)
    module bounds min_modules · open[j] ≤ modules[j] ≤ max_modules · open[j]
    sites         Σ_j open[j] = n  (imposed)  or  min_sites ≤ Σ_j open[j] ≤ max_sites
Objective (EUR a year)
      Σ_j (O[j] + A·SC[j]) · open[j]            site overhead + annualised site capex
    + Σ_j A·MC[j] · modules[j]                  annualised capex per module (equipment + buildings + land)
    + Σ_{j,g} (lab[j] + en[j]) · flow[j,g]      labour and energy per bottle
    + Σ_{j,g} (τ[j,g] + β[j,g]) · flow[j,g]     outbound finished goods (+ inbound bulk, optional)
transport_only: objective = transport only, capacity not modelled (classic demand-weighted p-median),
the number of sites must be imposed.

Transport per unit: km = haversine × detour factor of the origin region; cost = road rate × km up to
`sea_threshold_km`, beyond it sea fixed + sea rate × km (as the fictional data generator quotes long-haul lanes).

Greenfield building block (for step 12, the existing-network MIP)
-----------------------------------------------------------------
`greenfield_candidates(benchmarks, archetype="bottling", annualisation=None, regions=None, countries=None)`
returns one row per candidate location with complete benchmarks (pandas.DataFrame):

| column                        | unit                | meaning                                                    |
|-------------------------------|---------------------|------------------------------------------------------------|
| location_id, country, region, city, lat, lon | — | candidate (from the benchmark `locations` table)         |
| annual_site_fixed_cost_eur    | EUR / year          | overhead × country index + A × site capex (paid if open)   |
| annual_module_fixed_cost_eur  | EUR / year / module | A × capex per module (paid per module installed)           |
| annual_fixed_cost_eur         | EUR / year          | annual_site_fixed_cost_eur + min_modules × annual_module_fixed_cost_eur (smallest open site) |
| variable_cost_eur_per_bottle  | EUR / bottle        | labour_eur_per_bottle + energy_eur_per_bottle              |
| labour_eur_per_bottle, energy_eur_per_bottle | EUR / bottle | breakdown of the variable conversion cost          |
| module_capacity_bottles       | bottles / year      | capacity of one module (before max utilisation)            |
| min_modules, max_modules      | modules             | bounds when the site is open                               |
| capex_per_module_eur          | EUR one-off         | equipment (global price) + buildings + land of one module  |
| site_capex_eur                | EUR one-off         | site capex × country index (local works)                   |
| overhead_eur                  | EUR / year          | fixed overhead × country index                             |
| lead_time_months              | months              | build lead time                                            |
| annualisation_factor          | —                   | A used for the annual figures                              |
| source                        | text                | sources of every benchmark row used ("; "-joined)          |
| confidence                    | high/medium/low     | the LOWEST confidence of the rows used                     |

Locations whose benchmarks are incomplete are not returned; they are listed in `df.attrs["exclusions"]`
(DataFrame: location_id, reason). Nothing is filled. `annualisation=None` uses config/center_of_gravity.yaml.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd
import pyomo.environ as pyo
import yaml

from backend.model.costs import annualisation_factor, haversine_km

from .benchmarks import COUNTRIES_PATH, Benchmarks

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CFG = ROOT / "config" / "center_of_gravity.yaml"
COMPONENTS = ["site_overhead", "site_capex_annualised", "module_capex_annualised", "labour", "energy",
              "transport_outbound", "transport_inbound"]
COMPONENT_LABELS = {
    "site_overhead": "Site fixed overhead",
    "site_capex_annualised": "Site capex (annualised)",
    "module_capex_annualised": "Capacity modules capex (annualised)",
    "labour": "Labour",
    "energy": "Energy",
    "transport_outbound": "Finished-goods transport to markets",
    "transport_inbound": "Inbound bulk from distilleries",
}
CONF_RANK = {"low": 0, "medium": 1, "high": 2}
SCALE = 1e6     # flows are modelled in millions of bottles


def load_config(path: Path | str = DEFAULT_CFG) -> dict:
    return yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}


# --------------------------------------------------------------------------- #
# Annualisation
# --------------------------------------------------------------------------- #
def annualisation_params(data=None, cfg: dict | None = None) -> tuple[float, dict]:
    """Factor A from the consolidated `parameters` table if it has wacc / amortization_years / method, else from
    config/center_of_gravity.yaml — then flagged as an assumption."""
    cfg = cfg or load_config()
    dflt = cfg.get("annualisation", {}) or {}
    vals: dict = dict(method=str(dflt.get("method", "crf")), wacc=float(dflt.get("wacc", 0.08)),
                      years=float(dflt.get("years", 10)))
    origin = {k: "config/center_of_gravity.yaml (ASSUMPTION)" for k in vals}
    if data is not None and "parameters" in data.tables:
        p = dict(zip(data["parameters"].key.astype(str), data["parameters"].value))
        for k, pk in (("wacc", "wacc"), ("years", "amortization_years"), ("method", "annualization_method")):
            v = p.get(pk)
            if v is not None and not (isinstance(v, float) and math.isnan(v)) and str(v).strip() not in ("", "<NA>"):
                vals[k] = str(v).strip() if k == "method" else float(v)
                origin[k] = f"consolidated parameters.{pk}"
    a = annualisation_factor(vals["method"], vals["wacc"], vals["years"])
    return a, dict(factor=a, **vals, origin=origin,
                   assumption=any("ASSUMPTION" in o for o in origin.values()))


# --------------------------------------------------------------------------- #
# Candidates (and the greenfield building block)
# --------------------------------------------------------------------------- #
def _src(rows: list[pd.Series]) -> tuple[str, str]:
    sources = sorted({str(r["source"]) for r in rows if pd.notna(r["source"])})
    confs = [str(r["confidence"]) for r in rows if pd.notna(r["confidence"]) and str(r["confidence"]) in CONF_RANK]
    conf = min(confs, key=lambda c: CONF_RANK[c]) if confs else "unknown"
    return "; ".join(sources), conf


def greenfield_candidates(benchmarks: Benchmarks, archetype: str = "bottling", annualisation: float | None = None,
                          regions: list[str] | None = None, countries: list[str] | None = None) -> pd.DataFrame:
    """One row per candidate location with its annual fixed cost, variable conversion cost per bottle, capacity
    modules, one-off capex and lead time (contract in the module docstring)."""
    if annualisation is None:
        annualisation = annualisation_params(None)[0]
    A = float(annualisation)
    b = benchmarks
    arch = b["site_archetypes"][b["site_archetypes"].archetype.eq(archetype).fillna(False).astype(bool)]
    norm = b["operating_norms"][b["operating_norms"].archetype.eq(archetype).fillna(False).astype(bool)]
    if arch.empty or norm.empty:
        raise ValueError(f"archetype '{archetype}' missing in site_archetypes / operating_norms of the benchmarks")
    a, nm = arch.iloc[0], norm.iloc[0]
    need_a = ["capacity_unit_bottles", "capex_per_capacity_unit", "site_capex", "fixed_overhead_per_year",
              "operator_fte_per_capacity_unit", "technician_fte_per_capacity_unit", "supervisor_fte_per_capacity_unit",
              "plant_m2_per_capacity_unit", "warehouse_m2_per_capacity_unit", "land_m2_per_capacity_unit",
              "lead_time_months", "module_capacity_bottles", "min_modules", "max_modules"]
    miss = [c for c in need_a if pd.isna(a[c])] + [c for c in ("electricity_kwh_per_bottle", "gas_kwh_per_bottle")
                                                   if pd.isna(nm[c])]
    if miss:
        raise ValueError(f"archetype '{archetype}': benchmark value(s) missing: {', '.join(miss)}")
    unit = float(a.capacity_unit_bottles)
    mod_units = float(a.module_capacity_bottles) / unit

    loc = b["locations"]
    if regions:
        loc = loc[loc.region.isin(regions)]
    if countries:
        loc = loc[loc.country.isin(countries)]
    lab, en, rs = b["labour"], b["energy"], b["real_estate"]
    lg = b["logistics"]
    rows, excl = [], []
    for _, l in loc.iterrows():
        why = []
        if any(pd.isna(l[c]) for c in ("lat", "lon", "country", "region")):
            why.append("location coordinates / country / region missing")
        lr = lab[lab.location_id.eq(l.location_id).fillna(False).astype(bool)]
        if lr.empty:
            lr = lab[lab.country.eq(l.country).fillna(False).astype(bool) & lab.location_id.isna()]
        er = en[en.country.eq(l.country).fillna(False).astype(bool)]
        rr = rs[rs.country.eq(l.country).fillna(False).astype(bool)]
        gr = lg[(lg.region.eq(l.region) & lg.flow_type.eq("finished")).fillna(False).astype(bool)]
        for name, t, cols in (("labour", lr, ["operator_cost_per_fte", "technician_cost_per_fte", "supervisor_cost_per_fte"]),
                              ("energy", er, ["electricity_per_mwh", "gas_per_mwh"]),
                              ("real_estate", rr, ["land_per_m2", "plant_construction_per_m2",
                                                   "warehouse_construction_per_m2", "country_cost_index"]),
                              ("logistics (finished)", gr, ["road_cost_per_unit_km", "sea_fixed_per_unit",
                                                            "sea_cost_per_unit_km", "sea_threshold_km", "detour_factor"])):
            if t.empty:
                why.append(f"no {name} benchmark")
            elif t[cols].iloc[0].isna().any():
                why.append(f"{name} benchmark incomplete ({', '.join(c for c in cols if pd.isna(t[c].iloc[0]))})")
        if why:
            excl.append(dict(location_id=l.location_id, reason="; ".join(why)))
            continue
        L, E, R = lr.iloc[0], er.iloc[0], rr.iloc[0]
        idx = float(R.country_cost_index)
        labour = (a.operator_fte_per_capacity_unit * L.operator_cost_per_fte
                  + a.technician_fte_per_capacity_unit * L.technician_cost_per_fte
                  + a.supervisor_fte_per_capacity_unit * L.supervisor_cost_per_fte) / unit
        energy = (nm.electricity_kwh_per_bottle * E.electricity_per_mwh + nm.gas_kwh_per_bottle * E.gas_per_mwh) / 1000.0
        capex_module = mod_units * (a.capex_per_capacity_unit
                                    + a.plant_m2_per_capacity_unit * R.plant_construction_per_m2
                                    + a.warehouse_m2_per_capacity_unit * R.warehouse_construction_per_m2
                                    + a.land_m2_per_capacity_unit * R.land_per_m2)
        site_capex = float(a.site_capex) * idx
        overhead = float(a.fixed_overhead_per_year) * idx
        source, conf = _src([l, L, E, R, gr.iloc[0], a, nm])
        site_fixed = overhead + A * site_capex
        rows.append(dict(
            location_id=l.location_id, country=l.country, region=l.region, city=l.city, lat=float(l.lat),
            lon=float(l.lon), annual_site_fixed_cost_eur=site_fixed, annual_module_fixed_cost_eur=A * capex_module,
            annual_fixed_cost_eur=site_fixed + int(a.min_modules) * A * capex_module,
            variable_cost_eur_per_bottle=labour + energy, labour_eur_per_bottle=labour, energy_eur_per_bottle=energy,
            module_capacity_bottles=float(a.module_capacity_bottles), min_modules=int(a.min_modules),
            max_modules=int(a.max_modules), capex_per_module_eur=capex_module, site_capex_eur=site_capex,
            overhead_eur=overhead, lead_time_months=float(a.lead_time_months), annualisation_factor=A,
            country_cost_index=idx, source=source, confidence=conf))
    out = pd.DataFrame(rows, columns=GREENFIELD_COLUMNS)
    out.attrs["exclusions"] = pd.DataFrame(excl, columns=["location_id", "reason"])
    out.attrs["archetype"] = archetype
    return out


GREENFIELD_COLUMNS = [
    "location_id", "country", "region", "city", "lat", "lon", "annual_site_fixed_cost_eur",
    "annual_module_fixed_cost_eur", "annual_fixed_cost_eur", "variable_cost_eur_per_bottle", "labour_eur_per_bottle",
    "energy_eur_per_bottle", "module_capacity_bottles", "min_modules", "max_modules", "capex_per_module_eur",
    "site_capex_eur", "overhead_eur", "lead_time_months", "annualisation_factor", "country_cost_index", "source",
    "confidence"]


# --------------------------------------------------------------------------- #
# Transport
# --------------------------------------------------------------------------- #
def unit_transport_cost(km_straight, rate: pd.Series | dict) -> np.ndarray:
    """EUR per unit for a straight-line distance: detour, then road up to the threshold, sea formula beyond."""
    km = np.asarray(km_straight, dtype=float) * float(rate["detour_factor"])
    road = km * float(rate["road_cost_per_unit_km"])
    sea = float(rate["sea_fixed_per_unit"]) + km * float(rate["sea_cost_per_unit_km"])
    return np.where(km > float(rate["sea_threshold_km"]), sea, road)


def _rate(benchmarks: Benchmarks, region: str, flow_type: str) -> pd.Series | None:
    lg = benchmarks["logistics"]
    r = lg[(lg.region.eq(region) & lg.flow_type.eq(flow_type)).fillna(False).astype(bool)]
    return None if r.empty else r.iloc[0]


# --------------------------------------------------------------------------- #
# Demand
# --------------------------------------------------------------------------- #
def demand_groups(data, by_category: bool = False, inbound_bulk: bool = False,
                  countries_path: Path | str = COUNTRIES_PATH) -> tuple[pd.DataFrame, list[dict]]:
    """Demand aggregated by market country (× category, × distillery). Coordinates: countries.csv.
    Returns (groups, exclusions). Rows without a country, coordinates or volume are left out and listed."""
    excl: list[dict] = []
    dem = data["demand"][["product_id", "market_id", "bottles"]].copy()
    bad = dem.bottles.isna() | (dem.bottles <= 0)
    if bad.any():
        excl.append(dict(item="demand", key=f"{int(bad.sum())} row(s)", reason="bottles missing or ≤ 0: left out"))
    dem = dem[~bad]
    mk = data["markets"][["market_id", "country"]]
    dem = dem.merge(mk, on="market_id", how="left")
    for m in sorted(dem.market_id[dem.country.isna()].unique()):
        excl.append(dict(item="market", key=m, reason="market without a country: its demand is left out"))
    dem = dem[dem.country.notna()]
    keys = ["country"]
    if by_category or inbound_bulk:
        pr = data["products"][["product_id", "category", "distillery_id", "liters_per_bottle"]]
        dem = dem.merge(pr, on="product_id", how="left")
    if by_category:
        miss = dem.category.isna()
        for p in sorted(dem.product_id[miss].unique())[:50]:
            excl.append(dict(item="product", key=p, reason="category unknown: its demand is left out"))
        dem = dem[~miss]
        keys.append("category")
    if inbound_bulk:
        miss = dem.distillery_id.isna() | dem.liters_per_bottle.isna()
        for p in sorted(dem.product_id[miss].unique())[:50]:
            excl.append(dict(item="product", key=p, reason="distillery or litres per bottle unknown: demand left out"))
        dem = dem[~miss]
        dem["litres"] = dem.bottles * dem.liters_per_bottle
        keys.append("distillery_id")
    agg = {"bottles": ("bottles", "sum")} | ({"litres": ("litres", "sum")} if inbound_bulk else {})
    g = dem.groupby(keys, as_index=False).agg(**agg)
    if inbound_bulk:
        g["liters_per_bottle"] = g.litres / g.bottles
        g = g.drop(columns="litres")
    ref = pd.read_csv(countries_path, keep_default_na=False).set_index("iso2")
    g["lat"] = g.country.map(ref.lat)
    g["lon"] = g.country.map(ref.lon)
    g["market_region"] = g.country.map(ref.region)
    g["country_name"] = g.country.map(ref.name_en)
    nocoord = g.lat.isna() | g.lon.isna()
    for c in sorted(g.country[nocoord].unique()):
        excl.append(dict(item="market", key=c, reason="country not in config/reference/countries.csv: demand left out"))
    g = g[~nocoord].reset_index(drop=True)
    g.insert(0, "group_id", g[keys].astype(str).agg("|".join, axis=1))
    return g, excl


# --------------------------------------------------------------------------- #
# Instance, model, solve
# --------------------------------------------------------------------------- #
@dataclass
class CogInstance:
    candidates: pd.DataFrame     # greenfield_candidates() columns
    groups: pd.DataFrame         # group_id, country, (category), (distillery_id, liters_per_bottle), lat, lon, bottles
    lanes: pd.DataFrame          # location_id, group_id, km, outbound_eur_per_bottle, inbound_eur_per_bottle
    settings: dict
    annualisation: dict
    exclusions: pd.DataFrame = field(default_factory=lambda: pd.DataFrame(columns=["item", "key", "reason"]))


def build_instance(benchmarks: Benchmarks, data, settings: dict, distilleries: pd.DataFrame | None = None) -> CogInstance:
    """Candidates from the benchmarks, demand groups from the consolidated data, and the transport cost of every
    candidate → group lane. Nothing is filled: incomplete inputs are left out and listed in `exclusions`."""
    A, ann = annualisation_params(data, settings)
    cands = greenfield_candidates(benchmarks, settings.get("archetype", "bottling"), A,
                                  settings.get("candidate_regions") or None, settings.get("candidate_countries") or None)
    excl = [dict(item="candidate", key=r.location_id, reason=r.reason) for r in cands.attrs["exclusions"].itertuples()]
    inbound = bool(settings.get("inbound_bulk"))
    groups, gx = demand_groups(data, bool(settings.get("by_category")), inbound)
    excl += gx
    if cands.empty:
        raise ValueError("no candidate location with complete benchmarks (see the exclusions / benchmark findings)")
    if groups.empty:
        raise ValueError("no demand to serve (demand / markets tables empty or without coordinates)")

    J, G = len(cands), len(groups)
    km = haversine_km(cands.lat.to_numpy()[:, None], cands.lon.to_numpy()[:, None],
                      groups.lat.to_numpy()[None, :], groups.lon.to_numpy()[None, :])
    out = np.zeros((J, G))
    for i, reg in enumerate(cands.region):
        out[i] = unit_transport_cost(km[i], _rate(benchmarks, reg, "finished"))
    inb = np.zeros((J, G))
    if inbound:
        dist = distilleries if distilleries is not None else data["sites"][data["sites"].site_type == "distillery"]
        dist = dist.set_index("site_id")
        for gi, (did, lpb) in enumerate(zip(groups.distillery_id, groups.liters_per_bottle)):
            if did not in dist.index or pd.isna(dist.at[did, "lat"]):
                raise ValueError(f"inbound bulk: distillery {did} has no coordinates in the consolidated sites table")
            rate = _rate(benchmarks, str(dist.at[did, "region"]), "bulk")
            if rate is None or rate[["road_cost_per_unit_km", "sea_fixed_per_unit", "sea_cost_per_unit_km",
                                     "sea_threshold_km", "detour_factor"]].isna().any():
                raise ValueError(f"inbound bulk: no complete bulk logistics benchmark for region "
                                 f"'{dist.at[did, 'region']}' (distillery {did})")
            dkm = haversine_km(float(dist.at[did, "lat"]), float(dist.at[did, "lon"]), cands.lat.to_numpy(),
                               cands.lon.to_numpy())
            inb[:, gi] = unit_transport_cost(dkm, rate) * float(lpb)
    lanes = pd.DataFrame(dict(location_id=np.repeat(cands.location_id.to_numpy(), G),
                              group_id=np.tile(groups.group_id.to_numpy(), J), km=km.ravel(),
                              outbound_eur_per_bottle=out.ravel(), inbound_eur_per_bottle=inb.ravel()))
    return CogInstance(cands.reset_index(drop=True), groups, lanes, dict(settings), ann,
                       pd.DataFrame(excl, columns=["item", "key", "reason"]))


def build_model(inst: CogInstance) -> pyo.ConcreteModel:
    s = inst.settings
    transport_only = bool(s.get("transport_only"))
    n_sites = s.get("n_sites")
    if transport_only and n_sites in (None, ""):
        raise ValueError("transport_only needs an imposed number of sites (n_sites / --n-sites)")
    c = inst.candidates.set_index("location_id")
    d = dict(zip(inst.groups.group_id, inst.groups.bottles / SCALE))
    lane = {(j, g): (o, i) for j, g, o, i in zip(inst.lanes.location_id, inst.lanes.group_id,
                                                 inst.lanes.outbound_eur_per_bottle, inst.lanes.inbound_eur_per_bottle)}
    ubar = float(s.get("max_utilisation", 1.0))

    m = pyo.ConcreteModel(name="center_of_gravity")
    m.J = pyo.Set(initialize=list(c.index), ordered=True)
    m.G = pyo.Set(initialize=list(inst.groups.group_id), ordered=True)
    m.open = pyo.Var(m.J, within=pyo.Binary)
    m.modules = pyo.Var(m.J, within=pyo.NonNegativeIntegers,
                        bounds=lambda m, j: (0, 0 if transport_only else int(c.at[j, "max_modules"])))
    m.flow = pyo.Var(m.J, m.G, within=pyo.NonNegativeReals)
    q = pyo.quicksum
    A = inst.annualisation["factor"]
    m.cost = pyo.Expression(COMPONENTS, rule=lambda m, k: {
        "site_overhead": lambda: q(c.at[j, "overhead_eur"] * m.open[j] for j in m.J),
        "site_capex_annualised": lambda: q(A * c.at[j, "site_capex_eur"] * m.open[j] for j in m.J),
        "module_capex_annualised": lambda: q(c.at[j, "annual_module_fixed_cost_eur"] * m.modules[j] for j in m.J),
        "labour": lambda: q(c.at[j, "labour_eur_per_bottle"] * SCALE * m.flow[j, g] for j in m.J for g in m.G),
        "energy": lambda: q(c.at[j, "energy_eur_per_bottle"] * SCALE * m.flow[j, g] for j in m.J for g in m.G),
        "transport_outbound": lambda: q(lane[(j, g)][0] * SCALE * m.flow[j, g] for j in m.J for g in m.G),
        "transport_inbound": lambda: q(lane[(j, g)][1] * SCALE * m.flow[j, g] for j in m.J for g in m.G
                                       if lane[(j, g)][1]),
    }[k]())
    in_obj = ["transport_outbound", "transport_inbound"] if transport_only else COMPONENTS
    m.obj = pyo.Objective(expr=q(m.cost[k] for k in in_obj), sense=pyo.minimize)
    m.demand = pyo.Constraint(m.G, rule=lambda m, g: q(m.flow[j, g] for j in m.J) == d[g])
    m.link = pyo.Constraint(m.J, m.G, rule=lambda m, j, g: m.flow[j, g] <= d[g] * m.open[j])
    if not transport_only:
        K = {j: float(c.at[j, "module_capacity_bottles"]) / SCALE for j in c.index}
        m.capacity = pyo.Constraint(m.J, rule=lambda m, j: q(m.flow[j, g] for g in m.G) <= ubar * K[j] * m.modules[j])
        m.min_modules = pyo.Constraint(m.J, rule=lambda m, j: m.modules[j] >= int(c.at[j, "min_modules"]) * m.open[j])
        m.max_modules = pyo.Constraint(m.J, rule=lambda m, j: m.modules[j] <= int(c.at[j, "max_modules"]) * m.open[j])
    if not transport_only:   # capacity check before the solve, with a readable message
        cap = (ubar * c.module_capacity_bottles * c.max_modules).sort_values(ascending=False)
        n_max = len(c) if n_sites in (None, "") else int(n_sites)
        if s.get("max_sites") not in (None, "") and n_sites in (None, ""):
            n_max = min(n_max, int(s["max_sites"]))
        total = float(inst.groups.bottles.sum())
        if cap.head(n_max).sum() < total - 1:
            raise ValueError(f"{n_max} site(s) can supply at most {cap.head(n_max).sum() / 1e6:,.0f} M bottles "
                             f"(max_modules × module capacity × max_utilisation {ubar:g}) but the demand is "
                             f"{total / 1e6:,.0f} M bottles: allow more sites")
    if n_sites not in (None, ""):
        n = int(n_sites)
        if n < 1 or n > len(c):
            raise ValueError(f"n_sites = {n}: must be between 1 and the number of candidates ({len(c)})")
        m.n_sites = pyo.Constraint(expr=q(m.open[j] for j in m.J) == n)
    else:
        lo = int(s.get("min_sites") or 1)
        hi = s.get("max_sites")
        m.min_sites = pyo.Constraint(expr=q(m.open[j] for j in m.J) >= lo)
        if hi not in (None, ""):
            m.max_sites = pyo.Constraint(expr=q(m.open[j] for j in m.J) <= int(hi))
    return m


@dataclass
class CogSolution:
    status: str
    objective: float
    bound: float
    gap: float
    seconds: float
    costs: dict[str, float]          # EUR a year by component (for transport_only: the implied full cost)
    sites: pd.DataFrame              # one row per opened site
    assignment: pd.DataFrame         # flows candidate → group
    open: pd.Series


def solve(m: pyo.ConcreteModel, inst: CogInstance, solver_cfg: dict | None = None) -> CogSolution:
    import time

    from pyomo.contrib.appsi.base import TerminationCondition
    from pyomo.contrib.appsi.solvers import Highs

    cfg = solver_cfg or {}
    opt = Highs()
    opt.config.time_limit = float(cfg.get("time_limit_s", 300))
    opt.config.mip_gap = float(cfg.get("mip_gap", 0.001))
    opt.config.stream_solver = bool(cfg.get("log", False))
    opt.config.load_solution = False
    opt.highs_options = {"random_seed": int(cfg.get("random_seed", 0))}
    if cfg.get("threads"):
        opt.highs_options["threads"] = int(cfg["threads"])
    t0 = time.time()
    res = opt.solve(m)
    secs = time.time() - t0
    tc = res.termination_condition
    status = {TerminationCondition.optimal: "optimal", TerminationCondition.maxTimeLimit: "time_limit",
              TerminationCondition.infeasible: "infeasible",
              TerminationCondition.infeasibleOrUnbounded: "infeasible"}.get(tc, str(tc))
    if res.best_feasible_objective is None:
        raise RuntimeError(f"No feasible solution (solver status: {status}). Check the number of sites and the "
                           "capacity (max_modules × module capacity × max_utilisation) against the demand.")
    res.solution_loader.load_vars()
    obj, bound = float(res.best_feasible_objective), float(res.best_objective_bound)
    gap = abs(obj - bound) / max(abs(obj), 1e-9)
    return read_solution(m, inst, status, obj, bound, gap, secs)


def read_solution(m, inst: CogInstance, status, obj, bound, gap, secs) -> CogSolution:
    c = inst.candidates.set_index("location_id")
    s = inst.settings
    transport_only = bool(s.get("transport_only"))
    ubar = float(s.get("max_utilisation", 1.0))
    opened = pd.Series({j: int(round(m.open[j].value or 0)) for j in m.J}, name="open")
    rows = [(j, g, (m.flow[j, g].value or 0.0) * SCALE) for j in m.J for g in m.G]
    fl = pd.DataFrame(rows, columns=["location_id", "group_id", "bottles"])
    fl = fl[fl.bottles > 0.5].merge(inst.lanes, on=["location_id", "group_id"], how="left")
    gcols = [x for x in inst.groups.columns if x not in ("bottles",)]
    fl = fl.merge(inst.groups[gcols].rename(columns={"lat": "market_lat", "lon": "market_lon"}), on="group_id")
    fl = fl.merge(c[["city", "country", "lat", "lon"]].rename(columns={
        "city": "site_city", "country": "site_country", "lat": "site_lat", "lon": "site_lon"}),
        left_on="location_id", right_index=True)
    fl["transport_outbound_eur"] = fl.bottles * fl.outbound_eur_per_bottle
    fl["transport_inbound_eur"] = fl.bottles * fl.inbound_eur_per_bottle

    vol = fl.groupby("location_id").bottles.sum()
    sites = c.loc[opened.index[opened == 1]].copy()
    sites.index.name = "location_id"
    sites["volume_bottles"] = vol.reindex(sites.index).fillna(0.0)
    if transport_only:   # capacity not modelled: modules implied by the volume (for information)
        need = np.ceil(sites.volume_bottles / (ubar * sites.module_capacity_bottles) - 1e-9)
        sites["modules"] = np.maximum(need, sites.min_modules).astype(int)
        sites["modules_note"] = "implied by the volume (transport-only run: capacity not modelled)"
    else:
        sites["modules"] = [int(round(m.modules[j].value or 0)) for j in sites.index]
        sites["modules_note"] = ""
    sites["capacity_bottles"] = sites.modules * sites.module_capacity_bottles
    sites["utilisation"] = np.where(sites.capacity_bottles > 0, sites.volume_bottles / sites.capacity_bottles, np.nan)
    A = inst.annualisation["factor"]
    sites["site_overhead"] = sites.overhead_eur
    sites["site_capex_annualised"] = A * sites.site_capex_eur
    sites["module_capex_annualised"] = sites.modules * sites.annual_module_fixed_cost_eur
    sites["labour"] = sites.volume_bottles * sites.labour_eur_per_bottle
    sites["energy"] = sites.volume_bottles * sites.energy_eur_per_bottle
    sites["transport_outbound"] = fl.groupby("location_id").transport_outbound_eur.sum().reindex(sites.index).fillna(0.0)
    sites["transport_inbound"] = fl.groupby("location_id").transport_inbound_eur.sum().reindex(sites.index).fillna(0.0)
    sites["total_eur"] = sites[COMPONENTS].sum(axis=1)
    sites["cost_eur_per_bottle"] = np.where(sites.volume_bottles > 0, sites.total_eur / sites.volume_bottles, np.nan)
    sites["markets_served"] = fl.groupby("location_id").country.nunique().reindex(sites.index).fillna(0).astype(int)
    sites["one_off_capex_eur"] = sites.site_capex_eur + sites.modules * sites.capex_per_module_eur
    sites = sites.reset_index()
    costs = {k: float(sites[k].sum()) for k in COMPONENTS}
    return CogSolution(status, obj, bound, gap, secs, costs, sites, fl.reset_index(drop=True), opened)
