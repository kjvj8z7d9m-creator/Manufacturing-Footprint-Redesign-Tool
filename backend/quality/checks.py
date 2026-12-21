"""Quality checks on the consolidated Excel (P2).

Each check is a function `(data, cfg) -> list[Finding]`, registered in `CHECKS`.
Adding a check = writing a function and decorating it with `@check(...)`.

Families:
- completeness : is the data the model needs present?
- master_data  : do the identifiers used exist in the master tables?
- consistency  : do the tables tell the same story?
- values       : are the values plausible?
- sources      : contradictions between sources and issues raised by ingestion
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

import numpy as np
import pandas as pd

from backend.model.io import Consolidated
from backend.model.schemas import TABLES

SEVERITIES = ("blocking", "warning", "info")


@dataclass
class Finding:
    check_id: str
    family: str
    severity: str
    table: str
    key: str
    message: str
    field: str = ""
    value: str = ""
    action: str = ""


@dataclass
class _Check:
    id: str
    family: str
    title: str
    fn: Callable


CHECKS: list[_Check] = []


def check(id: str, family: str, title: str):
    def deco(fn):
        CHECKS.append(_Check(id, family, title, fn))
        return fn
    return deco


def _key(row: pd.Series, spec_key) -> str:
    return "|".join(str(row[k]) for k in spec_key)


def _fmt(v) -> str:
    if v is None or v is pd.NA or (isinstance(v, float) and np.isnan(v)):
        return ""
    if isinstance(v, float):
        return f"{v:,.4g}"
    return str(v)


# =========================================================================== #
# Completeness
# =========================================================================== #
@check("C01", "completeness", "Required fields missing")
def missing_required(d: Consolidated, cfg: dict) -> list[Finding]:
    sev_map = cfg.get("missing_field_severity", {})
    out = []
    for name, spec in TABLES.items():
        df = d[name]
        for f in spec.required:
            sev = sev_map.get(f"{name}.{f}", "blocking")
            for _, r in df[df[f].isna()].iterrows():
                out.append(Finding("C01", "completeness", sev, name, _key(r, spec.key), f"{f} missing", field=f,
                                   action="Fill in the template or ask the client"))
    return out


@check("C02", "completeness", "Cost tables incomplete for the scope")
def missing_cost_rows(d: Consolidated, cfg: dict) -> list[Finding]:
    out = []
    sites = d["sites"]
    btl_regions = set(sites[sites.site_type == "bottling"].region.dropna())
    qualities = set(d["products"].quality.dropna())
    have = set(map(tuple, d["dry_goods_cost"][["region", "quality"]].astype(str).values))
    for reg in sorted(btl_regions):
        for q in sorted(qualities):
            if (reg, q) not in have:
                out.append(Finding("C02", "completeness", "blocking", "dry_goods_cost", f"{reg}|{q}",
                                   "Dry goods cost missing for a bottling region", action="Fill in the template"))
    # bulk: bottling regions; finished goods: bottling and DC regions
    dc_regions = set(sites[sites.site_type == "dc"].region.dropna())
    have = set(map(tuple, d["transport_rates"][["region", "flow_type"]].astype(str).values))
    for flow, regions in (("bulk", btl_regions), ("finished", btl_regions | dc_regions)):
        for reg in sorted(regions):
            if (reg, flow) not in have:
                out.append(Finding("C02", "completeness", "blocking", "transport_rates", f"{reg}|{flow}",
                                   f"{flow} transport rate missing for the region", action="Fill in the template"))
    return out


@check("C03", "completeness", "Bottling sites without fixed cost")
def bottling_without_fixed_cost(d: Consolidated, cfg: dict) -> list[Finding]:
    s = d["sites"]
    bad = s[(s.site_type == "bottling") & s.fixed_cost_eur.isna()]
    return [Finding("C03", "completeness", "blocking", "sites", r.site_id,
                    "Fixed cost missing: the saving of a closure would be understated at 0", field="fixed_cost_eur",
                    action="Get the site P&L") for _, r in bad.iterrows()]


@check("C04", "completeness", "Bottling costs missing (closure, line fixed)")
def missing_optimisation_costs(d: Consolidated, cfg: dict) -> list[Finding]:
    """Costs the optimisation uses that the schema does not mark as required for every site type:
    closure cost of a bottling site, fixed cost of a line. Severity from `missing_field_severity`."""
    sev_map = cfg.get("missing_field_severity", {})
    s, ln = d["sites"], d["lines"]
    out = [Finding("C04", "completeness", sev_map.get("sites.closure_cost_eur", "blocking"), "sites", r.site_id,
                   "closure_cost_eur missing: closing the site would look free of one-off costs",
                   field="closure_cost_eur", action="Ask the client for the closure cost estimate")
           for _, r in s[(s.site_type == "bottling") & s.closure_cost_eur.isna()].iterrows()]
    out += [Finding("C04", "completeness", sev_map.get("lines.fixed_cost_eur", "blocking"), "lines", r.line_id,
                    "fixed_cost_eur missing: stopping the line would show no saving", field="fixed_cost_eur",
                    action="Ask the client for the line fixed cost")
            for _, r in ln[ln.fixed_cost_eur.isna()].iterrows()]
    return out


# =========================================================================== #
# Master data
# =========================================================================== #
def _ids(d: Consolidated, site_type: str) -> set:
    s = d["sites"]
    return set(s[s.site_type == site_type].site_id.astype(str))


@check("R01", "master_data", "Products used but absent from the product master")
def products_unknown(d: Consolidated, cfg: dict) -> list[Finding]:
    known = set(d["products"].product_id.astype(str))
    out = []
    for t in ("demand", "baseline_allocation"):
        df = d[t]
        for pid in sorted(set(df.product_id.astype(str)) - known):
            vol = df[df.product_id == pid].bottles.sum()
            out.append(Finding("R01", "master_data", "blocking", t, pid,
                               f"Product absent from the product master ({vol / 1e6:.2f} M btl affected)",
                               action="Request the product sheet (category, quality, liquid type, distillery)"))
    return out


@check("R02", "master_data", "Identifiers pointing to a non-existent master record")
def broken_references(d: Consolidated, cfg: dict) -> list[Finding]:
    out = []
    btl, dst, dcs = _ids(d, "bottling"), _ids(d, "distillery"), _ids(d, "dc")
    mkts = set(d["markets"].market_id.astype(str))
    rules = [("products", "distillery_id", dst, "distillery"), ("lines", "site_id", btl, "bottling site"),
             ("markets", "dc_id", dcs, "distribution centre"), ("baseline_allocation", "site_id", btl, "bottling site"),
             ("demand", "market_id", mkts, "market"), ("transport_lanes", "origin_id", btl, "bottling site"),
             ("transport_lanes", "dest_id", dcs, "distribution centre")]
    for t, f, ref, label in rules:
        spec = TABLES[t]
        df = d[t]
        bad = df[df[f].notna() & ~df[f].astype(str).isin(ref)]
        for _, r in bad.iterrows():
            out.append(Finding("R02", "master_data", "blocking", t, _key(r, spec.key),
                               f"{f} = {r[f]} is not a known {label}", field=f, value=str(r[f])))
    return out


@check("R03", "master_data", "Bottling sites without any declared line")
def sites_without_lines(d: Consolidated, cfg: dict) -> list[Finding]:
    with_lines = set(d["lines"].site_id.astype(str))
    return [Finding("R03", "master_data", "warning", "sites", s, "Bottling site without any line",
                    action="Check the line capacities file")
            for s in sorted(_ids(d, "bottling") - with_lines)]


# =========================================================================== #
# Consistency
# =========================================================================== #
@check("K01", "consistency", "Baseline production ≠ demand, per product")
def baseline_vs_demand(d: Consolidated, cfg: dict) -> list[Finding]:
    tol = cfg["thresholds"]["baseline_vs_demand_rel"]
    dem = d["demand"].groupby("product_id").bottles.sum(min_count=1)
    base = d["baseline_allocation"].groupby("product_id").bottles.sum(min_count=1)
    out = []
    for pid in sorted(set(dem.index) | set(base.index)):
        a, b = dem.get(pid, np.nan), base.get(pid, np.nan)
        if pd.isna(a) or a == 0:
            out.append(Finding("K01", "consistency", "warning", "baseline_allocation", pid,
                               "Product bottled without any associated demand", value=_fmt(b)))
        elif pd.isna(b) or b == 0:
            out.append(Finding("K01", "consistency", "blocking", "demand", pid,
                               "Product sold without any current production site", value=_fmt(a),
                               action="Find the current bottling site"))
        elif abs(b - a) / a > tol:
            out.append(Finding("K01", "consistency", "warning", "baseline_allocation", pid,
                               f"Production {b / 1e6:.2f} M ≠ demand {a / 1e6:.2f} M ({(b / a - 1):+.0%})",
                               action="Check stocks, missing volumes or units"))
    return out


@check("K02", "consistency", "Production incompatible with the site's lines (clear / aged)")
def liquid_type_mismatch(d: Consolidated, cfg: dict) -> list[Finding]:
    p = d["products"].set_index("product_id").liquid_type
    site_types = d["lines"].groupby("site_id").liquid_type.apply(lambda s: set(s.dropna().astype(str)))
    out = []
    for _, r in d["baseline_allocation"].iterrows():
        lt = p.get(r.product_id)
        if pd.isna(lt) or r.site_id not in site_types.index:
            continue
        if lt not in site_types[r.site_id]:
            out.append(Finding("K02", "consistency", "warning", "baseline_allocation", f"{r.product_id}|{r.site_id}",
                               f"{lt} product bottled on a site without any {lt} line",
                               action="Check the liquid type of the product or of the lines"))
    return out


@check("K03", "consistency", "Baseline production above site capacity")
def site_overload(d: Consolidated, cfg: dict) -> list[Finding]:
    thr = cfg["thresholds"]["capacity_overload"]
    cap = d["lines"].groupby("site_id").capacity_bottles.sum(min_count=1)
    vol = d["baseline_allocation"].groupby("site_id").bottles.sum()
    out = []
    for sid, v in vol.items():
        c = cap.get(sid, np.nan)
        if not pd.isna(c) and c > 0 and v / c > thr:
            out.append(Finding("K03", "consistency", "warning", "lines", sid,
                               f"Production {v / 1e6:.1f} M > declared capacity {c / 1e6:.1f} M ({v / c:.0%})",
                               action="Capacity understated or lines missing"))
    return out


@check("K04", "consistency", "Active bottling sites without production")
def idle_sites(d: Consolidated, cfg: dict) -> list[Finding]:
    vol = d["baseline_allocation"].groupby("site_id").bottles.sum()
    s = d["sites"]
    active = s[(s.site_type == "bottling") & (s.is_active.fillna(True))]
    return [Finding("K04", "consistency", "info", "sites", sid, "Active site with no bottled volume in the baseline",
                    action="Dormant site? To confirm — natural closure candidate")
            for sid in active.site_id.astype(str) if vol.get(sid, 0) == 0]


# =========================================================================== #
# Values
# =========================================================================== #
POSITIVE = {"lines": ["capacity_bottles", "variable_conversion_cost_eur_per_bottle"], "demand": ["bottles"],
            "baseline_allocation": ["bottles"], "sites": ["fixed_cost_eur", "closure_cost_eur"],
            "dry_goods_cost": ["glass_eur", "carton_eur", "closure_eur", "label_eur"],
            "transport_rates": ["cost_per_km_per_unit"], "transport_lanes": ["cost_per_unit"]}


@check("V01", "values", "Negative or zero values")
def non_positive(d: Consolidated, cfg: dict) -> list[Finding]:
    out = []
    for t, fields in POSITIVE.items():
        spec = TABLES[t]
        for f in fields:
            df = d[t]
            for _, r in df[df[f].notna() & (df[f] <= 0)].iterrows():
                out.append(Finding("V01", "values", "blocking", t, _key(r, spec.key), f"{f} ≤ 0", field=f,
                                   value=_fmt(r[f])))
    return out


@check("V02", "values", "Unusual values")
def outliers(d: Consolidated, cfg: dict) -> list[Finding]:
    z_thr = cfg["thresholds"]["outlier_z"]
    lo, hi = cfg["thresholds"]["liters_per_bottle"]
    out = []
    p = d["products"]
    for _, r in p[p.liters_per_bottle.notna() & ~p.liters_per_bottle.between(lo, hi)].iterrows():
        out.append(Finding("V02", "values", "blocking", "products", r.product_id, "Bottle size out of bounds",
                           field="liters_per_bottle", value=_fmt(r.liters_per_bottle)))
    # gap to the median on log values, within homogeneous groups
    groups = [("lines", "variable_conversion_cost_eur_per_bottle", None), ("lines", "capacity_bottles", None),
              ("lines", "fixed_cost_eur", None), ("dry_goods_cost", "glass_eur", "quality"),
              ("sites", "fixed_cost_eur", "site_type")]
    for t, f, by in groups:
        df = d[t][d[t][f].notna() & (d[t][f] > 0)]
        spec = TABLES[t]
        for _, g in (df.groupby(by) if by else [(None, df)]):
            if len(g) < 8:
                continue
            x = np.log(g[f].astype(float))
            mad = np.median(np.abs(x - np.median(x))) * 1.4826
            if mad == 0:
                continue
            z = (x - np.median(x)) / mad
            for i in g.index[np.abs(z) > z_thr]:
                r = df.loc[i]
                out.append(Finding("V02", "values", "warning", t, _key(r, spec.key),
                                   f"Unusual {f} (×{np.exp(x[i] - np.median(x)):.2f} vs median)", field=f,
                                   value=_fmt(r[f]), action="Confirm the value with the client"))
    return out


# =========================================================================== #
# Sources
# =========================================================================== #
@check("S01", "sources", "Contradictions between sources")
def source_conflicts(d: Consolidated, cfg: dict) -> list[Finding]:
    c = d.controls.get("_conflicts", pd.DataFrame())
    out = []
    for _, r in c.iterrows():
        rel = r.get("rel_diff")
        diff = f" ({float(rel):+.0%})" if pd.notna(rel) else ""
        out.append(Finding("S01", "sources", "warning", str(r.table), str(r.key),
                           f"{r.field}: {_fmt(r.chosen_value)} kept ({r.chosen_source}) vs {_fmt(r.other_value)} "
                           f"({r.other_source}){diff}", field=str(r.field), value=_fmt(r.chosen_value),
                           action="Decide on the right value; correct the wrong source"))
    return out


@check("S02", "sources", "Issues met during ingestion")
def ingestion_issues(d: Consolidated, cfg: dict) -> list[Finding]:
    sev = cfg.get("ingestion_issue_severity", {})
    iss = d.controls.get("_issues", pd.DataFrame())
    if iss.empty:
        return []
    iss = iss.fillna("").astype(str)
    iss["_k"] = np.where(iss.key != "", iss.key, iss.value)
    out = []
    for (kind, table, k), g in iss.groupby(["kind", "table", "_k"], sort=True):
        s = sev.get(kind, "warning")
        if s == "ignore":
            continue
        n = len(g)
        out.append(Finding("S02", "sources", s, table, k,
                           f"{kind}: {g.message.iloc[0]}" + (f" (×{n})" if n > 1 else ""), field=kind,
                           value=g.value.iloc[0], action=f"See {g.ref.iloc[0]}"))
    return out
