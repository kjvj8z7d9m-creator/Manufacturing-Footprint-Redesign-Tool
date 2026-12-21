"""Footprint optimisation (P4): the MILP of docs/specs/00_scoping.md, section 4 — Pyomo + HiGHS, single year.

Sets
    P products with demand, L active bottling lines, S active bottling sites, K distribution centres.
Variables
    x[p,l] ≥ 0   bottles of p bottled on line l (created ONLY for allowed pairs: same liquid type, not
                 forbidden by a validated constraint of the register)
    y[p,s,k] ≥ 0 finished-goods flow of p from site s to DC k (created only towards DCs where p has demand)
    o[s] ∈ {0,1} site s is open
    u[l] ∈ {0,1} line l is active
    t[p,s] ≥ 0   volume of p transferred out of its baseline site s
    z[p,s] ∈ {0,1} product p is bottled on site s where it is not bottled today (needs a qualification:
                 trials, artwork / label registration, change parts, quality release). Only created when the
                 qualification cost is > 0, for the allowed (p, s) pairs outside today's allocation.
Constraints
    demand        Σ_s y[p,s,k] = d[p,k]
    conservation  Σ_k y[p,s,k] = Σ_{l∈L_s} x[p,l]
    capacity      Σ_p x[p,l] ≤ ū · cap[l] · u[l]   (ū = validated max_line_utilisation, else 1)
    line ⇒ site   u[l] ≤ o[s(l)]
    locks         o[s] = 1 (site_lock_open) / o[s] = 0 (site_force_close)
    bounds        Σ_{l∈sites} x[p,l] ≥ min / ≤ max (validated min_production / max_production)
    site volume   Σ_{p,l∈L_s} x[p,l] ≥ share · baseline volume of s (validated min_site_volume)
    transfers     t[p,s] ≥ baseline[p,s] − Σ_{l∈L_s} x[p,l]
    qualification Σ_{l∈L_s} x[p,l] ≤ D[p] · z[p,s]   (D[p] = total demand of p)
    min new run   Σ_{l∈L_s} x[p,l] ≥ min(Vmin, D[p]) · z[p,s]   (a new product × site is worth qualifying
                  only for a minimum annual volume — optimisation.yaml: min_volume_new_product_site)
    limits        Σ_s (1 − o[s]) ≤ max_closures ; one-off costs ≤ max_capex (only when validated)
Objective (annual EUR)
      Σ_s F[s]·o[s]                       site fixed costs
    + Σ_s A·Cclose[s]·(1 − o[s])          closure cost, annualised
    + Σ_l G[l]·u[l]                       line fixed costs
    + Σ_{p,l} c[l]·κ[p]·x[p,l]            variable conversion (line variable cost × product complexity)
    + Σ_{p,l} dg[p,s(l)]·x[p,l]           dry goods
    + Σ_{p,l} b[p,s(l)]·x[p,l]            bulk transport distillery → site
    + Σ_{p,s,k} τ[s,k]·y[p,s,k]           finished-goods transport site → DC
    + Σ_{p,s} A·TC·t[p,s]                 transfer cost per bottle moved, annualised
    + Σ_{p,s} A·QC·z[p,s]                 qualification of a product on a new site, annualised
                                          (both reported together as "transfer_annualised")

Fixed-cost absorption. A site's fixed cost F[s] and a line's fixed cost G[l] are paid once, as soon as the
site is open / the line is active, whatever the volume. Concentrating volume on fewer sites and lines
therefore spreads the same fixed costs over more bottles: the conversion cost per bottle
((F + ΣG) / volume + variable) falls as utilisation rises. Paying the fixed costs through the binaries o and u,
instead of a cost per bottle, is exactly what lets the solver see that trade-off (close a site, fill the others).

Every unit cost comes from backend.model.costs.unit_costs(): no cost is recomputed here.
Options (greenfield, co-packing, line conversion) are hooks: they are off unless validated in the register,
and V1 refuses to run if one is switched on (their costs are not modelled yet).
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd
import pyomo.environ as pyo

from backend.model.constraints import Compiled
from backend.model.costs import DcNetwork, UnitCosts
from backend.model.io import Consolidated

COST_COMPONENTS = ["site_fixed", "line_fixed", "variable_conversion", "dry_goods", "bulk_transport", "fg_transport",
                   "closure_annualised", "transfer_annualised", "dc_fixed", "last_mile_transport",
                   "dc_closure_annualised", "greenfield_capex_annualised"]
ONE_OFF_COMPONENTS = ("closure_annualised", "transfer_annualised", "dc_closure_annualised",
                      "greenfield_capex_annualised")
DC_COMPONENTS = ("dc_fixed", "last_mile_transport", "dc_closure_annualised")   # zero unless the DC layer is on
OBJECTIVES = ("net_of_one_offs", "recurring_only")


class OptionNotAvailable(RuntimeError):
    """An option was validated in the register but is not modelled in V1."""


@dataclass
class Instance:
    """Solver-ready data, built from the consolidated data, the compiled register and the unit costs."""
    sites: pd.DataFrame          # site_id, fixed_cost_eur, closure_cost_eur, closure_annualised_eur, locked_open, forced_closed
    lines: pd.DataFrame          # line_id, site_id, liquid_type, capacity_bottles, fixed_cost_eur
    pairs: pd.DataFrame          # product_id, line_id, site_id, variable_conversion, dry_goods, bulk, allowed
    demand: pd.DataFrame         # product_id, dc_id, bottles
    fg: pd.DataFrame             # site_id, dc_id, fg_eur_per_bottle
    baseline: pd.DataFrame       # product_id, site_id, bottles
    transfer_cost_per_bottle: float
    annualisation: float
    bounds: pd.DataFrame         # applied production bounds: constraint_id, kind, product_id, site_ids, bottles
    limits: dict
    options: dict
    applied_constraints: list[str]
    exclusions: pd.DataFrame = field(default_factory=lambda: pd.DataFrame(columns=["item", "key", "reason"]))
    site_bounds: pd.DataFrame = field(default_factory=lambda: pd.DataFrame(
        columns=["constraint_id", "site_id", "baseline_bottles", "bottles"]))   # applied minimum site volumes
    qualification_cost: float = 0.0   # one-off EUR per product bottled on a site where it is not bottled today
    min_new_volume: float = 0.0       # minimum annual bottles of a product on a site where it is not bottled today
    dc: DcNetwork | None = None       # DC layer: open / close DCs and re-assign markets (None = DCs fixed)
    objective: str = "net_of_one_offs"   # or "recurring_only": one-off costs reported, not optimised
    greenfield: pd.DataFrame | None = None   # greenfield candidates added as sites GF_… (see greenfield.py)
    greenfield_notes: pd.DataFrame | None = None   # candidates left out and why

    @property
    def gf_sites(self) -> set[str]:
        return set(self.greenfield.site_id) if self.greenfield is not None else set()

    @property
    def max_utilisation(self) -> float:
        v = self.limits.get("max_line_utilisation")
        return 1.0 if v is None else float(v)

    @property
    def allowed_pairs(self) -> pd.DataFrame:
        return self.pairs[self.pairs.allowed]


def _capex(data: Consolidated, capex_type: str) -> float:
    c = data["capex_catalog"].set_index("capex_type").value_eur
    v = c.get(capex_type)
    return float(v) if v is not None and pd.notna(v) else np.nan


def build_instance(data: Consolidated, comp: Compiled, uc: UnitCosts, min_new_volume: float = 0.0) -> Instance:
    """Collects everything the MILP needs. Nothing is filled in: an input that is missing is dropped from the
    model and listed in `exclusions` (the run refuses to go on with exclusions unless --allow-not-ready)."""
    for opt, on in comp.options.items():
        if on:
            raise OptionNotAvailable(
                f"Option '{opt}' is validated in config/constraints.yaml but is not modelled in V1 "
                f"(its costs are not in backend/model/costs.py yet). Set it back to proposed/false, or extend the model.")
    excl: list[dict] = []

    def exclude(item, key, reason):
        excl.append(dict(item=item, key=str(key), reason=reason))

    sites = uc.sites[["site_id", "fixed_cost_eur", "closure_cost_eur", "closure_annualised_eur"]].copy()
    for c in ("fixed_cost_eur", "closure_cost_eur"):
        for sid in sites.site_id[sites[c].isna()]:
            exclude("site cost", sid, f"{c} unknown: counted as 0 (NOT VALIDATED)")
    sites = sites.fillna({"fixed_cost_eur": 0.0, "closure_cost_eur": 0.0, "closure_annualised_eur": 0.0})
    sites["locked_open"] = sites.site_id.isin(comp.locked_open)
    sites["forced_closed"] = sites.site_id.isin(comp.forced_closed)

    lines = uc.lines[["line_id", "site_id", "liquid_type", "capacity_bottles", "fixed_cost_eur"]].copy()
    bad = lines.liquid_type.isna() | lines.capacity_bottles.isna()
    for lid in lines.line_id[bad]:
        exclude("line", lid, "liquid type or capacity unknown: line left out")
    lines = lines[~bad]
    for lid in lines.line_id[lines.fixed_cost_eur.isna()]:
        exclude("line cost", lid, "fixed_cost_eur unknown: counted as 0 (NOT VALIDATED)")
    lines = lines.fillna({"fixed_cost_eur": 0.0}).reset_index(drop=True)

    # product × line pairs with their unit costs (variable conversion, dry goods, bulk) — from unit_costs()
    pairs = uc.conversion.rename(columns={"variable_conversion_eur_per_bottle": "variable_conversion"})
    pairs = pairs[pairs.line_id.isin(lines.line_id)]
    pairs = pairs.merge(uc.dry_goods.rename(columns={"dry_goods_eur_per_bottle": "dry_goods"}),
                        on=["product_id", "site_id"], how="left")
    pairs = pairs.merge(uc.bulk[["product_id", "site_id", "bulk_eur_per_bottle"]].rename(
        columns={"bulk_eur_per_bottle": "bulk"}), on=["product_id", "site_id"], how="left")
    forb = set(map(tuple, comp.forbidden[["product_id", "line_id"]].values)) if len(comp.forbidden) else set()
    pairs["allowed"] = [(p, l) not in forb for p, l in zip(pairs.product_id, pairs.line_id)]
    unknown = pairs[["variable_conversion", "dry_goods", "bulk"]].isna().any(axis=1)
    for pid, g in pairs[unknown & pairs.allowed].groupby("product_id"):
        miss = sorted({c for c in ("variable_conversion", "dry_goods", "bulk") if g[c].isna().any()})
        exclude("product × line", pid, f"{len(g)} allowed line(s) left out: unit cost unknown ({', '.join(miss)})")
    pairs = pairs[~unknown].reset_index(drop=True)

    demand = uc.dc_demand[uc.dc_demand.bottles.notna() & (uc.dc_demand.bottles > 0) & uc.dc_demand.dc_id.notna()]
    possible = set(pairs.product_id[pairs.allowed])
    for pid, g in demand[~demand.product_id.isin(possible)].groupby("product_id"):
        exclude("demand", pid, f"{g.bottles.sum() / 1e6:.2f} M btl left out: no allowed line with a known cost")
    demand = demand[demand.product_id.isin(possible)].reset_index(drop=True)

    fg = uc.fg[["site_id", "dc_id", "fg_eur_per_bottle"]]
    for sid, g in fg[fg.fg_eur_per_bottle.isna()].groupby("site_id"):
        exclude("finished-goods lane", sid, f"{len(g)} lane(s) to DCs left out: transport cost unknown")
    fg = fg[fg.fg_eur_per_bottle.notna()].reset_index(drop=True)

    base = data["baseline_allocation"]
    base = base[base.site_id.isin(sites.site_id) & base.bottles.notna() & (base.bottles > 0)]
    base = base.groupby(["product_id", "site_id"], as_index=False).bottles.sum()

    tc = _capex(data, "transfer_cost_per_bottle")
    if np.isnan(tc):
        exclude("capex", "transfer_cost_per_bottle", "unknown: transfers counted as 0 (NOT VALIDATED)")
        tc = 0.0
    qc = _capex(data, "product_site_qualification")
    if np.isnan(qc):
        exclude("capex", "product_site_qualification",
                "unknown: qualifying a product on a new site counted as 0 (NOT VALIDATED)")
        qc = 0.0

    bounds = comp.production_bounds[comp.production_bounds.applied.astype(bool)] \
        if len(comp.production_bounds) else comp.production_bounds
    applied = [c.id for c in comp.register.constraints if c.is_applied]
    sb = comp.site_bounds
    sb = sb[sb.applied.astype(bool) & sb.site_id.isin(sites.site_id)] if len(sb) else sb
    return Instance(sites=sites.reset_index(drop=True), lines=lines, pairs=pairs, demand=demand, fg=fg, baseline=base,
                    transfer_cost_per_bottle=tc, annualisation=uc.annualisation, bounds=bounds.reset_index(drop=True),
                    limits=dict(comp.limits), options=dict(comp.options), applied_constraints=applied,
                    exclusions=pd.DataFrame(excl, columns=["item", "key", "reason"]),
                    site_bounds=sb[["constraint_id", "site_id", "baseline_bottles", "bottles"]].reset_index(drop=True),
                    qualification_cost=qc, min_new_volume=float(min_new_volume or 0.0))


# --------------------------------------------------------------------------- #
# Model
# --------------------------------------------------------------------------- #
def build_model(inst: Instance, capex_counts: tuple[str, ...] = ("closures", "transfers", "options"),
                x_index: pd.DataFrame | None = None, y_index: pd.DataFrame | None = None,
                with_constraints: bool = True) -> pyo.ConcreteModel:
    """Builds the MILP. `x_index` / `y_index` override the variable index (used to cost a fixed allocation,
    e.g. the baseline); by default x covers the allowed pairs and y the useful site → DC lanes."""
    pairs = (inst.allowed_pairs if x_index is None else x_index).reset_index(drop=True)
    pairs = pairs.assign(unit=pairs.variable_conversion + pairs.dry_goods + pairs.bulk)
    site_of_line = dict(zip(inst.lines.line_id, inst.lines.site_id))
    fg_cost = {(s, k): c for s, k, c in zip(inst.fg.site_id, inst.fg.dc_id, inst.fg.fg_eur_per_bottle)}

    if y_index is None:
        ps = pairs[["product_id", "site_id"]].drop_duplicates()
        if inst.dc is not None:   # every DC that may serve one of the product's markets
            pk = inst.dc.market_demand[["product_id", "market_id"]].merge(
                inst.dc.last_mile[["market_id", "dc_id"]], on="market_id")[["product_id", "dc_id"]].drop_duplicates()
        else:
            pk = inst.demand[["product_id", "dc_id"]]
        y_index = ps.merge(pk, on="product_id")
        y_index = y_index[[(s, k) in fg_cost for s, k in zip(y_index.site_id, y_index.dc_id)]]
    y_keys = list(zip(y_index.product_id, y_index.site_id, y_index.dc_id))
    x_keys = list(zip(pairs.product_id, pairs.line_id))

    m = pyo.ConcreteModel(name="footprint")
    m.S = pyo.Set(initialize=list(inst.sites.site_id), ordered=True)
    m.L = pyo.Set(initialize=list(inst.lines.line_id), ordered=True)
    m.X = pyo.Set(initialize=x_keys, dimen=2, ordered=True)
    m.Y = pyo.Set(initialize=y_keys, dimen=3, ordered=True)
    m.T = pyo.Set(initialize=list(zip(inst.baseline.product_id, inst.baseline.site_id)), dimen=2, ordered=True)
    m.x = pyo.Var(m.X, within=pyo.NonNegativeReals)
    m.y = pyo.Var(m.Y, within=pyo.NonNegativeReals)
    m.o = pyo.Var(m.S, within=pyo.Binary)
    m.u = pyo.Var(m.L, within=pyo.Binary)
    m.t = pyo.Var(m.T, within=pyo.NonNegativeReals)
    # new product × site pairs: allowed today's-register pairs outside the baseline allocation
    in_base = set(zip(inst.baseline.product_id, inst.baseline.site_id))
    new_ps = [] if inst.qualification_cost <= 0 and inst.min_new_volume <= 0 else sorted(
        {(p, site_of_line[l]) for p, l in x_keys} - in_base)
    m.N = pyo.Set(initialize=new_ps, dimen=2, ordered=True)
    m.z = pyo.Var(m.N, within=pyo.Binary)
    # DC layer: w[k] DC open, f[m,k] share of market m served by DC k (candidates only)
    dcn = inst.dc
    dcs = dcn.dcs.set_index("dc_id") if dcn is not None else pd.DataFrame()
    lm = dcn.last_mile if dcn is not None else pd.DataFrame(columns=["market_id", "dc_id", "eur_per_bottle"])
    mkt_total = dcn.market_demand.groupby("market_id").bottles.sum().to_dict() if dcn is not None else {}
    lm = lm[lm.market_id.isin(list(mkt_total))]
    m.K = pyo.Set(initialize=list(dcs.index), ordered=True)
    m.F = pyo.Set(initialize=list(zip(lm.market_id, lm.dc_id)), dimen=2, ordered=True)
    m.w = pyo.Var(m.K, within=pyo.Binary)
    m.f = pyo.Var(m.F, bounds=(0, 1))
    lm_cost = {(a, k): c for a, k, c in zip(lm.market_id, lm.dc_id, lm.eur_per_bottle)}
    # greenfield: one-off capex of each site opened and each module (pseudo-line) built
    gf = inst.greenfield.set_index("site_id") if inst.greenfield is not None else pd.DataFrame()
    gf_sites = [s for s in m.S if s in gf.index]
    gf_lines = [l for l in m.L if site_of_line[l] in gf.index]
    existing = [s for s in m.S if s not in gf.index]

    sites = inst.sites.set_index("site_id")
    lines = inst.lines.set_index("line_id")
    A = inst.annualisation
    col = {c: dict(zip(x_keys, pairs[c])) for c in ("variable_conversion", "dry_goods", "bulk")}

    # ---- cost components (named, so the results can explain the savings lever by lever)
    q = pyo.quicksum
    m.cost = pyo.Expression(COST_COMPONENTS, rule=lambda m, c: {
        "site_fixed": lambda: q(sites.at[s, "fixed_cost_eur"] * m.o[s] for s in m.S),
        "closure_annualised": lambda: q(sites.at[s, "closure_annualised_eur"] * (1 - m.o[s]) for s in m.S),
        "line_fixed": lambda: q(lines.at[l, "fixed_cost_eur"] * m.u[l] for l in m.L),
        "variable_conversion": lambda: q(col["variable_conversion"][k] * m.x[k] for k in m.X),
        "dry_goods": lambda: q(col["dry_goods"][k] * m.x[k] for k in m.X),
        "bulk_transport": lambda: q(col["bulk"][k] * m.x[k] for k in m.X),
        "fg_transport": lambda: q(fg_cost[(s, k)] * m.y[p, s, k] for p, s, k in m.Y),
        "transfer_annualised": lambda: (q(A * inst.transfer_cost_per_bottle * m.t[k] for k in m.T)
                                        + q(A * inst.qualification_cost * m.z[k] for k in m.N)),
        "dc_fixed": lambda: q(dcs.at[k, "fixed_cost_eur"] * m.w[k] for k in m.K),
        "last_mile_transport": lambda: q(lm_cost[(a, k)] * mkt_total[a] * m.f[a, k] for a, k in m.F),
        "dc_closure_annualised": lambda: q(dcs.at[k, "closure_annualised_eur"] * (1 - m.w[k]) for k in m.K),
        "greenfield_capex_annualised": lambda: (
            q(A * gf.at[s, "site_capex_eur"] * m.o[s] for s in gf_sites)
            + q(A * gf.at[site_of_line[l], "capex_per_module_eur"] * m.u[l] for l in gf_lines)),
    }[c]())
    if inst.objective not in OBJECTIVES:
        raise ValueError(f"objective must be one of {OBJECTIVES}, not {inst.objective!r}")
    in_objective = [c for c in COST_COMPONENTS
                    if inst.objective == "net_of_one_offs" or c not in ONE_OFF_COMPONENTS]
    m.total = pyo.Expression(expr=q(m.cost[c] for c in COST_COMPONENTS))   # always reported
    m.obj = pyo.Objective(expr=q(m.cost[c] for c in in_objective), sense=pyo.minimize)
    m.transfer_one_off = pyo.Expression(expr=q(inst.transfer_cost_per_bottle * m.t[k] for k in m.T)
                                        + q(inst.qualification_cost * m.z[k] for k in m.N))
    m.one_off = pyo.Expression(expr=q(sites.at[s, "closure_cost_eur"] * (1 - m.o[s]) for s in m.S)
                               + q(dcs.at[k, "closure_cost_eur"] * (1 - m.w[k]) for k in m.K)
                               + q(gf.at[s, "site_capex_eur"] * m.o[s] for s in gf_sites)
                               + q(gf.at[site_of_line[l], "capex_per_module_eur"] * m.u[l] for l in gf_lines)
                               + m.transfer_one_off)
    if not with_constraints:
        return m

    # ---- index helpers
    x_by_line: dict[str, list] = {}
    x_by_ps: dict[tuple, list] = {}
    for p, l in x_keys:
        x_by_line.setdefault(l, []).append((p, l))
        x_by_ps.setdefault((p, site_of_line[l]), []).append((p, l))
    y_by_pk: dict[tuple, list] = {}
    y_by_ps: dict[tuple, list] = {}
    for p, s, k in y_keys:
        y_by_pk.setdefault((p, k), []).append((p, s, k))
        y_by_ps.setdefault((p, s), []).append((p, s, k))

    if dcn is None:
        dem = {(p, k): b for p, k, b in zip(inst.demand.product_id, inst.demand.dc_id, inst.demand.bottles)}
        unreachable = [pk for pk in dem if pk not in y_by_pk]
        if unreachable:
            raise RuntimeError(f"{len(unreachable)} (product, DC) demands cannot be served by any allowed site, "
                               f"e.g. {unreachable[:5]}")
        m.demand = pyo.Constraint(list(dem), rule=lambda m, p, k: q(m.y[i] for i in y_by_pk[(p, k)]) == dem[(p, k)])
    else:
        # DC layer: what reaches DC k = the demand of the markets it serves; each market is fully served
        md = dcn.market_demand
        cand: dict[str, list] = {}
        for a, k in m.F:
            cand.setdefault(a, []).append(k)
        dterms: dict[tuple, list] = {}
        for p, a, b in zip(md.product_id, md.market_id, md.bottles):
            for k in cand.get(a, []):
                dterms.setdefault((p, k), []).append((float(b), a))
        m.demand = pyo.Constraint(list(dterms), rule=lambda m, p, k: (
            q(m.y[i] for i in y_by_pk.get((p, k), [])) == q(b * m.f[a, k] for b, a in dterms[(p, k)])))
        m.assign = pyo.Constraint(list(cand), rule=lambda m, a: q(m.f[a, k] for k in cand[a]) == 1)
        m.dc_open = pyo.Constraint(m.F, rule=lambda m, a, k: m.f[a, k] <= m.w[k])
        if inst.limits.get("max_dc_closures") is not None:
            m.max_dc_closures = pyo.Constraint(expr=q(1 - m.w[k] for k in m.K) <= float(inst.limits["max_dc_closures"]))
    ps_keys = sorted(set(x_by_ps) | set(y_by_ps))
    m.conservation = pyo.Constraint(ps_keys, rule=lambda m, p, s: (
        q(m.y[i] for i in y_by_ps.get((p, s), [])) == q(m.x[i] for i in x_by_ps.get((p, s), []))))
    m.capacity = pyo.Constraint(m.L, rule=lambda m, l: (
        q(m.x[i] for i in x_by_line.get(l, [])) <= inst.max_utilisation * lines.at[l, "capacity_bottles"] * m.u[l]))
    m.line_site = pyo.Constraint(m.L, rule=lambda m, l: m.u[l] <= m.o[lines.at[l, "site_id"]])
    base = {(p, s): b for p, s, b in zip(inst.baseline.product_id, inst.baseline.site_id, inst.baseline.bottles)}
    m.transfer = pyo.Constraint(m.T, rule=lambda m, p, s: (
        m.t[p, s] >= base[(p, s)] - q(m.x[i] for i in x_by_ps.get((p, s), []))))
    # a product can only be bottled on a new site once it is qualified there (big-M = its total demand)
    total_demand = inst.demand.groupby("product_id").bottles.sum().to_dict()
    m.qualification = pyo.Constraint(m.N, rule=lambda m, p, s: (
        q(m.x[i] for i in x_by_ps.get((p, s), [])) <= float(total_demand.get(p, 0.0)) * m.z[p, s]))
    if inst.min_new_volume > 0:
        m.min_new_run = pyo.Constraint(m.N, rule=lambda m, p, s: (
            q(m.x[i] for i in x_by_ps.get((p, s), []))
            >= min(inst.min_new_volume, float(total_demand.get(p, 0.0))) * m.z[p, s]))

    for s in sites.index[sites.locked_open]:
        m.o[s].fix(1)
    for s in sites.index[sites.forced_closed]:
        m.o[s].fix(0)

    m.bounds = pyo.ConstraintList()
    for _, b in inst.bounds.iterrows():
        sids = [s for s in str(b.site_ids).split(";") if s]
        terms = [m.x[i] for s in sids for i in x_by_ps.get((b.product_id, s), [])]
        lhs = q(terms) if terms else 0
        if b.kind == "min":
            if not terms and b.bottles > 0:
                raise RuntimeError(f"{b.constraint_id}: minimum production of {b.product_id} on {sids} "
                                   f"but no allowed line there")
            m.bounds.add(lhs >= b.bottles)
        elif terms:
            m.bounds.add(lhs <= b.bottles)

    x_by_site: dict[str, list] = {}
    for p, l in x_keys:
        x_by_site.setdefault(site_of_line[l], []).append((p, l))
    m.site_volume = pyo.ConstraintList()
    for _, b in inst.site_bounds.iterrows():
        if b.bottles > 0:
            m.site_volume.add(q(m.x[i] for i in x_by_site.get(b.site_id, [])) >= b.bottles)

    if inst.limits.get("max_closures") is not None:   # closures of existing sites only (a greenfield is not "closed")
        m.max_closures = pyo.Constraint(expr=q(1 - m.o[s] for s in existing) <= float(inst.limits["max_closures"]))
    if gf_sites:
        if inst.limits.get("max_greenfields") is not None:
            m.max_greenfields = pyo.Constraint(expr=q(m.o[s] for s in gf_sites) <= float(inst.limits["max_greenfields"]))
        # identical modules: build them in order (removes symmetric solutions)
        m.gf_order = pyo.ConstraintList()
        for s in gf_sites:
            for lt in ("clear", "aged"):
                mods = sorted((l for l in gf_lines if l.startswith(f"{s}_{lt}_")), key=lambda x: int(x.rsplit("_", 1)[1]))
                for a, b in zip(mods, mods[1:]):
                    m.gf_order.add(m.u[a] >= m.u[b])
    if inst.limits.get("max_capex") is not None:
        parts = []
        if "closures" in capex_counts:
            parts.append(q(sites.at[s, "closure_cost_eur"] * (1 - m.o[s]) for s in m.S))
        if "transfers" in capex_counts:
            parts.append(m.transfer_one_off)
        if "options" in capex_counts and gf_sites:
            parts.append(q(gf.at[s, "site_capex_eur"] * m.o[s] for s in gf_sites)
                         + q(gf.at[site_of_line[l], "capex_per_module_eur"] * m.u[l] for l in gf_lines))
        m.max_capex = pyo.Constraint(expr=q(parts) <= float(inst.limits["max_capex"]))
    return m


# --------------------------------------------------------------------------- #
# Solve and read the solution
# --------------------------------------------------------------------------- #
@dataclass
class Solution:
    status: str                  # optimal | time_limit | infeasible | …
    objective: float
    bound: float
    gap: float
    seconds: float
    costs: dict[str, float]
    one_off: float
    x: pd.DataFrame              # product_id, line_id, site_id, bottles
    y: pd.DataFrame              # product_id, site_id, dc_id, bottles
    o: pd.Series                 # site_id → 0/1
    u: pd.Series                 # line_id → 0/1
    t: pd.DataFrame              # product_id, site_id, bottles
    w: pd.Series = field(default_factory=lambda: pd.Series(dtype=int, name="open"))       # dc_id → 0/1 (DC layer)
    f: pd.DataFrame = field(default_factory=lambda: pd.DataFrame(columns=["market_id", "dc_id", "share"]))


def solve(m: pyo.ConcreteModel, inst: Instance, solver_cfg: dict | None = None, zero: float = 1.0) -> Solution:
    import time

    from pyomo.contrib.appsi.base import TerminationCondition
    from pyomo.contrib.appsi.solvers import Highs

    cfg = solver_cfg or {}
    opt = Highs()
    opt.config.time_limit = float(cfg.get("time_limit_s", 300))
    opt.config.mip_gap = float(cfg.get("mip_gap", 0.005))
    opt.config.stream_solver = bool(cfg.get("log", False))
    opt.config.load_solution = False
    # fixed seed (HiGHS default is 0, set explicitly so the run is reproducible by construction)
    opt.highs_options = {"random_seed": int(cfg.get("random_seed", 0))}
    if cfg.get("threads"):
        opt.highs_options["threads"] = int(cfg["threads"])
    # deterministic budget: a node limit stops the search at the same point on every machine,
    # unlike the time limit (kept only as a safety net)
    if cfg.get("max_nodes"):
        opt.highs_options["mip_max_nodes"] = int(cfg["max_nodes"])
    t0 = time.time()
    res = opt.solve(m)
    secs = time.time() - t0
    tc = res.termination_condition
    status = {TerminationCondition.optimal: "optimal", TerminationCondition.maxTimeLimit: "time_limit",
              TerminationCondition.maxIterations: "node_limit", TerminationCondition.infeasible: "infeasible",
              TerminationCondition.infeasibleOrUnbounded: "infeasible"}.get(tc, str(tc))
    if res.best_feasible_objective is None:
        raise RuntimeError(f"No feasible solution found (solver status: {status}). "
                           "Check the validated constraints (capacity of the allowed zones, locks, bounds).")
    res.solution_loader.load_vars()
    obj, bound = float(res.best_feasible_objective), float(res.best_objective_bound)
    gap = abs(obj - bound) / max(abs(obj), 1e-9)
    # the reported objective is always the total annual cost (one-offs included), whatever was optimised;
    # bound and gap stay those of the optimised objective
    return _read(m, inst, status, float(pyo.value(m.total)), bound, gap, secs, zero)


# --------------------------------------------------------------------------- #
# Transparency: what the model contains, and a fingerprint of it
# --------------------------------------------------------------------------- #
BLOCKS = [  # (component, kind, meaning, where it comes from)
    ("x", "variable", "bottles of product p on line l (only allowed pairs exist)", "products × lines, minus C001–C005"),
    ("y", "variable", "finished-goods flow of p from site s to DC k", "demand by DC (markets → DC)"),
    ("o", "variable (0/1)", "site s open", "bottling sites; fixed to 1 by site_lock_open (C006)"),
    ("u", "variable (0/1)", "line l active", "bottling lines"),
    ("t", "variable", "bottles of p transferred out of its current site s", "baseline allocation"),
    ("demand", "constraint", "Σ_s y[p,s,k] = demand[p,k]", "demand table"),
    ("conservation", "constraint", "Σ_k y[p,s,k] = Σ_{l∈s} x[p,l]", "structure"),
    ("capacity", "constraint", "Σ_p x[p,l] ≤ max utilisation × capacity[l] × u[l]", "lines.capacity_bottles, C014"),
    ("line_site", "constraint", "u[l] ≤ o[site of l]", "structure"),
    ("transfer", "constraint", "t[p,s] ≥ baseline[p,s] − Σ_{l∈s} x[p,l]", "baseline allocation"),
    ("bounds", "constraint", "Σ x[p,l] over the sites ≥ min (or ≤ max)", "min_production / max_production (C007)"),
    ("site_volume", "constraint", "Σ_{p,l∈s} x[p,l] ≥ share × current volume of s", "min_site_volume (C013)"),
    ("max_closures", "constraint", "Σ_s (1 − o[s]) ≤ limit", "max_closures (C009, per scenario)"),
    ("max_capex", "constraint", "one-off costs ≤ limit", "max_capex (C008)"),
    ("footprint_cuts", "constraint", "the next solution must open / close a different set of sites", "near-optimal alternatives"),
]


def model_card(m: pyo.ConcreteModel, inst: Instance) -> pd.DataFrame:
    """One row per block of the model: what it means, how many variables / equations it holds, where it comes from."""
    rows = []
    for name, kind, meaning, origin in BLOCKS:
        comp = getattr(m, name, None)
        if comp is None:
            continue
        n = len(comp) if hasattr(comp, "__len__") else 1
        fixed = sum(1 for v in comp.values() if v.fixed) if kind.startswith("variable") else None
        rows.append(dict(block=name, kind=kind, meaning=meaning, count=n, fixed=fixed, origin=origin))
    n_forb = int((~inst.pairs.allowed).sum())
    rows.append(dict(block="(no variable)", kind="excluded pairs", meaning="product × line pairs with no x variable",
                     count=n_forb, fixed=None, origin="forbidden by validated constraints (C001–C005…)"))
    return pd.DataFrame(rows)


def write_lp(m: pyo.ConcreteModel, path) -> str:
    """Writes the model as a readable LP file (names like x(PRD_0001,BTL_005_L3)) and returns its SHA-256.
    Same data + same register + same settings ⇒ same file ⇒ same fingerprint."""
    import gzip
    import hashlib
    import tempfile
    from pathlib import Path

    with tempfile.TemporaryDirectory() as tmp:
        lp = Path(tmp) / "model.lp"
        m.write(str(lp), io_options={"symbolic_solver_labels": True})
        text = lp.read_bytes()
    digest = hashlib.sha256(text).hexdigest()
    if path is not None:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "wb") as raw, gzip.GzipFile(fileobj=raw, mode="wb", mtime=0) as f:
            f.write(text)
    return digest


REPRODUCIBLE_STATUSES = ("optimal", "node_limit", "evaluated")


def is_reproducible(sol: Solution) -> bool:
    """Stopped on the MIP gap or on the node limit (both independent of the machine's speed), not on the clock."""
    return sol.status in REPRODUCIBLE_STATUSES


def exclude_footprint(m: pyo.ConcreteModel, open_sites: pd.Series) -> bool:
    """No-good cut on the site footprint: forbids this exact set of open / closed sites, so the next solve
    returns the best *different* footprint (used to show near-optimal alternatives). Returns False when every
    site is fixed (locked open / forced closed) and no other footprint exists."""
    free = [s for s in m.S if not m.o[s].fixed]
    if not free:
        return False
    if not hasattr(m, "footprint_cuts"):
        m.footprint_cuts = pyo.ConstraintList()
    m.footprint_cuts.add(pyo.quicksum((1 - m.o[s]) if int(open_sites[s]) == 1 else m.o[s] for s in free) >= 1)
    return True


def evaluate(m: pyo.ConcreteModel, inst: Instance, zero: float = 1.0) -> Solution:
    """Reads a model whose variables are all fixed (e.g. the baseline allocation): no solver needed."""
    obj = float(pyo.value(m.total))
    return _read(m, inst, "evaluated", obj, obj, 0.0, 0.0, zero)


def _read(m, inst, status, obj, bound, gap, secs, zero) -> Solution:
    site_of_line = dict(zip(inst.lines.line_id, inst.lines.site_id))
    x = pd.DataFrame([(p, l, site_of_line[l], m.x[p, l].value or 0.0) for p, l in m.X],
                     columns=["product_id", "line_id", "site_id", "bottles"])
    y = pd.DataFrame([(p, s, k, m.y[p, s, k].value or 0.0) for p, s, k in m.Y],
                     columns=["product_id", "site_id", "dc_id", "bottles"])
    t = pd.DataFrame([(p, s, m.t[p, s].value or 0.0) for p, s in m.T], columns=["product_id", "site_id", "bottles"])
    o = pd.Series({s: int(round(m.o[s].value or 0)) for s in m.S}, name="open")
    u = pd.Series({l: int(round(m.u[l].value or 0)) for l in m.L}, name="active")
    costs = {c: float(pyo.value(m.cost[c])) for c in COST_COMPONENTS}
    w = pd.Series({k: int(round(m.w[k].value or 0)) for k in m.K}, name="open", dtype=int)
    f = pd.DataFrame([(a, k, m.f[a, k].value or 0.0) for a, k in m.F], columns=["market_id", "dc_id", "share"])
    return Solution(status, obj, bound, gap, secs, costs, float(pyo.value(m.one_off)),
                    x[x.bottles > zero].reset_index(drop=True), y[y.bottles > zero].reset_index(drop=True),
                    o, u, t[t.bottles > zero].reset_index(drop=True), w, f[f.share > 1e-6].reset_index(drop=True))


# --------------------------------------------------------------------------- #
# Baseline scenario: today's allocation costed with the optimisation's objective
# --------------------------------------------------------------------------- #
def baseline_solution(inst: Instance, fg_flows: pd.DataFrame, zero: float = 1.0) -> Solution:
    """Production fixed to the baseline allocation, split across the site's lines of the product's liquid type
    in proportion to their capacity (same rule as backend/model/costs.py), finished-goods flows fixed to the
    baseline flows of costs.baseline_cost(), every site open and every line active, no transfer.
    Pairs forbidden by today's register are kept: this is the as-is, not a feasible plan."""
    split = inst.baseline.merge(inst.pairs[["product_id", "line_id", "site_id", "variable_conversion",
                                            "dry_goods", "bulk"]], on=["product_id", "site_id"], how="inner")
    split = split.merge(inst.lines[["line_id", "capacity_bottles"]], on="line_id")
    split["share"] = split.capacity_bottles / split.groupby(["product_id", "site_id"]).capacity_bottles.transform("sum")
    split["bottles_fixed"] = split.bottles * split.share
    flows = fg_flows[fg_flows.bottles.notna() & (fg_flows.bottles > 0)]
    # lanes without a known cost only exist on incomplete (not validated) data: they are left out
    flows = flows.merge(inst.fg[["site_id", "dc_id"]], on=["site_id", "dc_id"])
    m = build_model(inst, x_index=split, y_index=flows[["product_id", "site_id", "dc_id"]], with_constraints=False)
    for (p, l), v in zip(zip(split.product_id, split.line_id), split.bottles_fixed):
        m.x[p, l].fix(v)
    for (p, s, k), v in zip(zip(flows.product_id, flows.site_id, flows.dc_id), flows.bottles):
        m.y[p, s, k].fix(v)
    gf = inst.gf_sites
    site_of = dict(zip(inst.lines.line_id, inst.lines.site_id))
    for s in m.S:
        m.o[s].fix(0 if s in gf else 1)          # greenfield candidates do not exist today
    for l in m.L:
        m.u[l].fix(0 if site_of[l] in gf else 1)
    for k in m.T:
        m.t[k].fix(0)
    for k in m.K:
        m.w[k].fix(1)
    if inst.dc is not None:      # today's market → DC assignment
        cur = set(zip(inst.dc.last_mile.market_id[inst.dc.last_mile.current], inst.dc.last_mile.dc_id[inst.dc.last_mile.current]))
        for a, k in m.F:
            m.f[a, k].fix(1.0 if (a, k) in cur else 0.0)
    return evaluate(m, inst, zero)
