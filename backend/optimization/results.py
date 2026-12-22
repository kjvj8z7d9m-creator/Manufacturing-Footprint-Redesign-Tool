"""Scenario outputs (P4): tables built from the baseline and the optimised solutions, written to Excel + JSON.

Every figure is read from the two `Solution` objects (same objective, same unit costs), so the
baseline column and the scenario column are always comparable.
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import numpy as np
import pandas as pd
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

from .model import COST_COMPONENTS, ONE_OFF_COMPONENTS, Instance, Solution

HEADER_FILL = PatternFill("solid", fgColor="1F3864")
LEVER_LABELS = {
    "site_fixed": "Site fixed costs",
    "line_fixed": "Line fixed costs",
    "variable_conversion": "Variable conversion (line variable × complexity)",
    "dry_goods": "Dry goods",
    "bulk_transport": "Bulk transport distillery → site",
    "fg_transport": "Finished-goods transport site → DC",
    "closure_annualised": "Closure costs (annualised one-off)",
    "transfer_annualised": "Transfer costs (annualised one-off)",
    "dc_fixed": "DC fixed costs",
    "last_mile_transport": "Last-mile transport DC → market",
    "dc_closure_annualised": "DC closure costs (annualised one-off)",
    "greenfield_capex_annualised": "Greenfield capex (annualised one-off)",
}
NOT_VALIDATED = "NOT VALIDATED DATA"


def _div(a, b):
    a, b = np.asarray(a, dtype=float), np.asarray(b, dtype=float)
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.where(b > 0, a / b, np.nan)


def _line_view(sol: Solution, inst: Instance) -> pd.DataFrame:
    var = inst.pairs.set_index(["product_id", "line_id"]).variable_conversion
    x = sol.x.copy()
    x["variable_eur"] = x.bottles * var.reindex(list(zip(x.product_id, x.line_id))).to_numpy()
    lv = x.groupby("line_id").agg(volume=("bottles", "sum"), variable_eur=("variable_eur", "sum"))
    ln = inst.lines.set_index("line_id").join(lv).fillna({"volume": 0.0, "variable_eur": 0.0})
    ln["active"] = sol.u.reindex(ln.index).fillna(0).astype(int)
    return ln


def site_master(inst: Instance, data) -> pd.DataFrame:
    """Sites of the consolidated data + greenfield candidates of the run (name, country, zone, lat, lon)."""
    m = data["sites"].set_index("site_id")[["name", "country", "zone", "lat", "lon"]]
    if inst.greenfield is not None and len(inst.greenfield):
        g = inst.greenfield.set_index("site_id")[["name", "country", "lat", "lon"]].assign(zone=None)
        m = pd.concat([m, g[["name", "country", "zone", "lat", "lon"]]])
    return m


def site_table(base: Solution, scen: Solution, inst: Instance, data) -> pd.DataFrame:
    s_master = site_master(inst, data)
    out = inst.sites.set_index("site_id")[["fixed_cost_eur", "closure_cost_eur", "locked_open", "forced_closed"]].copy()
    out = s_master[["name", "country", "zone", "lat", "lon"]].reindex(out.index).join(out)
    for tag, sol in (("before", base), ("after", scen)):
        ln = _line_view(sol, inst)
        ln["fixed_paid"] = ln.fixed_cost_eur * ln.active
        ln["cap_active"] = ln.capacity_bottles * ln.active
        g = ln.groupby("site_id").agg(volume=("volume", "sum"), variable=("variable_eur", "sum"),
                                     line_fixed=("fixed_paid", "sum"), capacity=("cap_active", "sum"),
                                     lines_active=("active", "sum"))
        out[f"open_{tag}"] = sol.o.reindex(out.index).fillna(0).astype(int)
        out = out.join(g.add_suffix(f"_{tag}"))
        out[f"site_fixed_{tag}"] = out.fixed_cost_eur * out[f"open_{tag}"]
        out[f"utilisation_{tag}"] = _div(out[f"volume_{tag}"], out[f"capacity_{tag}"])
        fixed = out[f"site_fixed_{tag}"] + out[f"line_fixed_{tag}"]
        out[f"fixed_eur_per_bottle_{tag}"] = _div(fixed, out[f"volume_{tag}"])
        out[f"conversion_eur_per_bottle_{tag}"] = _div(fixed + out[f"variable_{tag}"], out[f"volume_{tag}"])
    gf = out.index.isin(list(inst.gf_sites))
    out["status"] = np.where(gf, "GREENFIELD", np.where(out.open_after == 1, "open", "CLOSED"))
    out["closure_one_off_eur"] = np.where((out.open_after == 0) & ~gf, out.closure_cost_eur, 0.0)
    out = out[~gf | (out.open_after == 1)]          # candidates not opened are not sites
    cols = ["name", "country", "zone", "lat", "lon", "status", "locked_open", "volume_before", "volume_after",
            "capacity_before", "capacity_after", "utilisation_before", "utilisation_after", "lines_active_before",
            "lines_active_after", "site_fixed_before", "site_fixed_after", "line_fixed_before", "line_fixed_after",
            "variable_before", "variable_after", "fixed_eur_per_bottle_before", "fixed_eur_per_bottle_after",
            "conversion_eur_per_bottle_before", "conversion_eur_per_bottle_after", "closure_one_off_eur"]
    return out[cols].rename(columns={"variable_before": "variable_conversion_before",
                                     "variable_after": "variable_conversion_after"}).reset_index()


def line_table(base: Solution, scen: Solution, inst: Instance) -> pd.DataFrame:
    b, a = _line_view(base, inst), _line_view(scen, inst)
    out = inst.lines.set_index("line_id")[["site_id", "liquid_type", "capacity_bottles", "fixed_cost_eur"]].copy()
    out["active_before"], out["active_after"] = b.active, a.active
    out["volume_before"], out["volume_after"] = b.volume, a.volume
    out["utilisation_before"] = _div(out.volume_before, out.capacity_bottles)
    out["utilisation_after"] = _div(out.volume_after, out.capacity_bottles)
    return out.reset_index()


def allocation_table(base: Solution, scen: Solution, inst: Instance, data) -> pd.DataFrame:
    before = base.x.groupby(["product_id", "site_id"]).bottles.sum().rename("bottles_before")
    after = scen.x.groupby(["product_id", "site_id"]).bottles.sum().rename("bottles_after")
    tr = scen.t.set_index(["product_id", "site_id"]).bottles.rename("transferred_out")
    out = pd.concat([before, after, tr], axis=1).fillna(0.0).reset_index()
    out["change"] = out.bottles_after - out.bottles_before
    p = data["products"].set_index("product_id")[["brand", "quality", "category", "liquid_type", "origin_tag"]]
    out = out.join(p, on="product_id")
    return out[["product_id", "brand", "quality", "category", "liquid_type", "origin_tag", "site_id",
                "bottles_before", "bottles_after", "change", "transferred_out"]].sort_values(["product_id", "site_id"])


def flow_table(sol: Solution, inst: Instance, data) -> pd.DataFrame:
    fg = inst.fg.set_index(["site_id", "dc_id"]).fg_eur_per_bottle
    f = sol.y.groupby(["site_id", "dc_id"]).agg(bottles=("bottles", "sum"), products=("product_id", "nunique"))
    f = f.reset_index()
    f["fg_eur_per_bottle"] = fg.reindex(list(zip(f.site_id, f.dc_id))).to_numpy()
    f["fg_eur"] = f.bottles * f.fg_eur_per_bottle
    loc = site_master(inst, data)[["name", "lat", "lon"]]
    f = f.join(loc.add_prefix("site_"), on="site_id").join(loc.add_prefix("dc_"), on="dc_id")
    return f[["site_id", "site_name", "site_lat", "site_lon", "dc_id", "dc_name", "dc_lat", "dc_lon", "bottles",
              "products", "fg_eur_per_bottle", "fg_eur"]]


def savings_table(base: Solution, scen: Solution) -> pd.DataFrame:
    rows = [dict(lever=c, label=LEVER_LABELS[c], baseline_eur=base.costs[c], scenario_eur=scen.costs[c])
            for c in COST_COMPONENTS]
    rows.append(dict(lever="TOTAL", label="Total annual cost", baseline_eur=base.objective, scenario_eur=scen.objective))
    df = pd.DataFrame(rows)
    df["savings_eur"] = df.baseline_eur - df.scenario_eur
    df["savings_pct_of_baseline_total"] = df.savings_eur / base.objective
    return df


def _reproducible_row(ctx: dict, scen: Solution) -> tuple:
    """Every solve of the scenario counts (best + alternatives): one solve stopped by the clock is enough to make
    the set of results — and the choice of the best — depend on the machine's speed."""
    alt = ctx.get("alternatives")
    statuses = list(alt.solver_status) if alt is not None and len(alt) else [scen.status]
    clocked = [s for s in statuses if s == "time_limit"]
    if not clocked:
        return ("Reproducible", "yes", "every solve stopped on the MIP gap or the node limit (not on the clock): "
                                       "same data + model + settings + solver version ⇒ same result")
    return ("Reproducible", "NOT GUARANTEED",
            f"{len(clocked)} of {len(statuses)} solve(s) stopped by the time limit: the result depends on the "
            "machine's speed — raise solver.time_limit_s or lower solver.max_nodes in config/optimisation.yaml")


def new_product_sites(sol: Solution, inst: Instance) -> set[tuple[str, str]]:
    """(product, site) pairs bottled in the solution but not in today's allocation."""
    made = set(zip(sol.x.product_id, sol.x.site_id))
    return made - set(zip(inst.baseline.product_id, inst.baseline.site_id))


def one_off_transfers(sol: Solution, inst: Instance) -> float:
    """One-off transfer costs: bottles moved × cost per bottle + new product × site pairs × qualification cost."""
    return float(inst.transfer_cost_per_bottle * sol.t.bottles.sum()
                 + inst.qualification_cost * len(new_product_sites(sol, inst)))


def _not_modelled(impact: pd.DataFrame | None) -> str:
    """Mandatory client rules that the model cannot express (custom type, not rejected): never silently omitted."""
    if impact is None or not len(impact) or "type" not in impact:
        return "-"
    cm = impact[(impact.type == "custom") & (impact.status != "rejected") & impact.note.str.contains("MANDATORY")]
    return ", ".join(cm.constraint_id) or "-"


def summary_table(ctx: dict) -> pd.DataFrame:
    base, scen, inst = ctx["baseline"], ctx["solution"], ctx["instance"]
    closures = float((inst.sites.set_index("site_id").closure_cost_eur * (1 - scen.o)).sum())
    dc_closures = (float((inst.dc.dcs.set_index("dc_id").closure_cost_eur * (1 - scen.w)).sum())
                   if inst.dc is not None and len(scen.w) else 0.0)
    transfers = one_off_transfers(scen, inst)
    one_off = closures + dc_closures + transfers
    recurring_base = base.objective - sum(base.costs[c] for c in ONE_OFF_COMPONENTS)
    recurring_scen = scen.objective - sum(scen.costs[c] for c in ONE_OFF_COMPONENTS)
    settings = ctx.get("settings") or {}
    recurring_savings = recurring_base - recurring_scen
    gfs = inst.gf_sites
    closed = sorted(s for s in scen.o.index[scen.o == 0] if s not in gfs)
    opened_gf = sorted(s for s in scen.o.index[scen.o == 1] if s in gfs)
    gf_meta = inst.greenfield.set_index("site_id") if inst.greenfield is not None else pd.DataFrame()
    gf_capex = (scen.costs.get("greenfield_capex_annualised", 0.0) / inst.annualisation
                if inst.annualisation else 0.0)
    one_off += gf_capex
    check = ctx["baseline_check"]
    rows = [
        ("Scenario", ctx["scenario"], ctx.get("scenario_label", "")),
        ("Run id", ctx.get("run_id") or "", f"derived from {ctx['parent_run_id']}" if ctx.get("parent_run_id") else ""),
        ("Variant", ctx.get("variant", "best"),
         "best solution found" if ctx.get("variant", "best") == "best" else "near-optimal alternative (other footprint)"),
        ("Run at", ctx["run_at"], ""),
        ("Data readiness", ctx["stamp"], "READINESS sheet of data/model/model_review.xlsx"),
        ("Constraints applied (validated)", ", ".join(inst.applied_constraints), "snapshot: CONSTRAINTS sheet"),
        ("Client rules NOT modelled (mandatory)", _not_modelled(ctx.get("constraints")),
         "custom rules: results do not enforce them — see the CONSTRAINTS sheet"),
        ("Options", ", ".join(f"{k}={v}" for k, v in inst.options.items()), ""),
        ("Objective", inst.objective,
         "total annual cost incl. annualised one-offs" if inst.objective == "net_of_one_offs"
         else "recurring costs only: one-off costs are reported, not optimised"),
        ("Optimised layers", "bottling + distribution centres" if inst.dc is not None else "bottling",
         "distilleries and market demand fixed"),
        ("Run settings", ", ".join(f"{k}={v}" for k, v in settings.items()) or "scenario defaults", ""),
        ("", "", ""),
        ("Baseline annual cost (EUR)", base.objective, "today's allocation, costed with the optimisation's objective"),
        ("Optimised annual cost (EUR)", scen.objective, "including annualised one-off costs"),
        ("Annual savings (EUR)", base.objective - scen.objective, "net of annualised one-off costs"),
        ("Annual savings (%)", (base.objective - scen.objective) / base.objective, ""),
        ("Recurring savings before one-offs (EUR/year)", recurring_savings,
         "cash view: operating costs only (fixed, conversion, dry goods, transport) — excludes annualised one-offs; "
         "cash as long as the client's fixed costs exclude depreciation (D&A)"),
        ("Recurring savings (%)", recurring_savings / recurring_base if recurring_base else None, "of today's operating cost"),
        ("One-off: closures (EUR)", closures, "bottling sites"),
        ("One-off: DC closures (EUR)", dc_closures, "" if inst.dc is not None else "DC layer not optimised"),
        ("One-off: transfers (EUR)", transfers,
         f"{inst.transfer_cost_per_bottle:g} EUR per bottle moved + {inst.qualification_cost:,.0f} EUR per product "
         f"qualified on a new site"),
        ("New product × site qualifications", len(new_product_sites(scen, inst)),
         "products bottled on a site where they are not bottled today"),
        ("One-off: greenfield capex (EUR)", gf_capex,
         "site + modules built" if gfs else "greenfield option not enabled for this run"),
        ("One-off total (EUR)", one_off, "cash, spent once: closures + transfers + qualifications + greenfield capex"),
        ("Simple payback (years)", one_off / recurring_savings if recurring_savings > 0 else None,
         "one-off total / recurring savings"),
        ("", "", ""),
        ("Bottling sites open (before → after)", f"{int(base.o.sum())} → {int(scen.o.sum())}",
         f"incl. {len(opened_gf)} greenfield" if opened_gf else ""),
        ("Greenfield sites opened", ", ".join(f"{gf_meta.at[s, 'name']} ({gf_meta.at[s, 'country']})" for s in opened_gf)
         or ("-" if gfs else "option off"), f"{len(gfs)} candidates offered" if gfs else ""),
        ("Sites closed", ", ".join(closed) or "-", ""),
        ("Lines active (before → after)", f"{int(base.u.sum())} → {int(scen.u.sum())}", ""),
        ("DCs open (before → after)", f"{int(base.w.sum())} → {int(scen.w.sum())}" if inst.dc is not None else "-",
         ", ".join(sorted(scen.w.index[scen.w == 0])) or "no DC closed" if inst.dc is not None else "DCs fixed"),
        ("Volume transferred (bottles)", float(scen.t.bottles.sum()),
         f"{scen.t.bottles.sum() / max(base.x.bottles.sum(), 1):.1%} of baseline production"),
        ("Volume bottled — baseline (bottles)", float(base.x.bottles.sum()), "client's current production"),
        ("Volume bottled — scenario (bottles)", float(scen.x.bottles.sum()), "= demand served"),
        ("", "", ""),
        ("Solver status", scen.status, ""),
        ("MIP gap", scen.gap, f"target ≤ {ctx['solver_cfg'].get('mip_gap')}"),
        ("Best bound (EUR)", scen.bound, "no solution can cost less than this"),
        ("Solve time (s)", round(scen.seconds, 1), f"time limit {ctx['solver_cfg'].get('time_limit_s')} s"),
        ("Total run time (s)", round(ctx["run_seconds"], 1), ""),
        ("Baseline check", check["result"],
         f"model baseline {check['model']:,.0f} vs costs.baseline_cost() {check['reference']:,.0f} EUR "
         f"({check['rel_diff']:+.3%}, tolerance {check['tolerance']:.0%})"
         if check["reference"] == check["reference"] else "baseline_cost() incomplete: not checkable"),
        ("Items left out of the model", len(inst.exclusions), "see EXCLUSIONS" if len(inst.exclusions) else ""),
        ("Near-optimal alternatives", max(len(ctx.get("alternatives", [])) - 1, 0),
         f"other footprints within {ctx.get('alternatives_within', 0.01):.0%} of the best — see ALTERNATIVES"),
        _reproducible_row(ctx, scen),
        ("Data fingerprint", ctx.get("fingerprints", {}).get("data", ""), "SHA-256 of the consolidated tables"),
        ("Model fingerprint", ctx.get("fingerprints", {}).get("model", ""), "SHA-256 of model.lp (equations sent to the solver)"),
        ("Register fingerprint", ctx.get("fingerprints", {}).get("register", ""), "SHA-256 of constraints_snapshot.yaml"),
        ("Solver", f"{ctx.get('fingerprints', {}).get('solver', '')}, random_seed "
                   f"{ctx['solver_cfg'].get('random_seed', 0)}, threads {ctx['solver_cfg'].get('threads') or 'default'}", ""),
        ("Max line utilisation", inst.max_utilisation, "validated max_line_utilisation (C014)"
         if inst.limits.get("max_line_utilisation") is not None else "no limit validated"),
    ]
    return pd.DataFrame(rows, columns=["item", "value", "note"])


def _write(xw, name: str, df: pd.DataFrame, widths: dict | None = None):
    df.to_excel(xw, sheet_name=name, index=False)
    ws = xw.sheets[name]
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = HEADER_FILL
    for j, col in enumerate(df.columns, start=1):
        w = (widths or {}).get(col)
        if w is None:
            sample = df[col].astype(str).head(100)
            w = min(60, max(len(str(col)), *(sample.str.len().tolist() or [0])) + 2)
        ws.column_dimensions[get_column_letter(j)].width = w
    ws.freeze_panes = "B2"
    ws.auto_filter.ref = ws.dimensions


def dc_table(base: Solution, scen: Solution, inst: Instance) -> pd.DataFrame:
    """Each DC: open / closed, markets and volume served before / after (DC layer only)."""
    md = inst.dc.market_demand.groupby("market_id").bottles.sum() if inst.dc is not None else pd.Series(dtype=float)
    rows = []
    for k, r in (inst.dc.dcs.set_index("dc_id").iterrows() if inst.dc is not None else []):
        fb, fs = base.f[base.f.dc_id == k], scen.f[scen.f.dc_id == k]
        rows.append(dict(dc_id=k, name=r["name"], region=r["region"], lat=r["lat"], lon=r["lon"],
                         status="open" if int(scen.w.get(k, 1)) == 1 else "closed",
                         markets_before=int(len(fb)), markets_after=int(len(fs)),
                         volume_before=float((fb.share * fb.market_id.map(md)).sum()),
                         volume_after=float((fs.share * fs.market_id.map(md)).sum()),
                         fixed_cost_eur=r["fixed_cost_eur"],
                         closure_one_off_eur=r["closure_cost_eur"] if int(scen.w.get(k, 1)) == 0 else 0.0))
    return pd.DataFrame(rows)


def projects_table(sites: pd.DataFrame, alloc: pd.DataFrame, inst: Instance) -> pd.DataFrame:
    """Log of the projects a scenario implies — the building blocks of a later roadmap / cash curve.

    One row per site closure, greenfield opening, site → site volume transfer (a product's losses spread over its
    gains pro rata, as on the map) and site with lines stopped. One-off costs are those the model counts; annual
    savings are not split by project (they come from the network as a whole)."""
    rows: list[dict] = []
    name = sites.set_index("site_id").name.to_dict()
    for r in sites.itertuples():
        if r.status == "CLOSED" and r.volume_before > 0:
            rows.append(dict(type="Site closure", from_site=r.site_id, to_site="", bottles=float(r.volume_before),
                             products=None, new_qualifications=None, one_off_eur=float(r.closure_one_off_eur),
                             description=f"Close {r.name} ({r.country})"))
        elif r.status == "GREENFIELD":
            rows.append(dict(type="Greenfield opening", from_site="", to_site=r.site_id, bottles=float(r.volume_after),
                             products=None, new_qualifications=None, one_off_eur=None,
                             description=f"Build a new site at {r.name} (capex annualised in the recurring cost)"))
        elif r.status == "open" and (r.lines_active_after or 0) < (r.lines_active_before or 0):
            n = int(r.lines_active_before - r.lines_active_after)
            rows.append(dict(type="Lines stopped", from_site=r.site_id, to_site="", bottles=None, products=None,
                             new_qualifications=None, one_off_eur=None, description=f"Stop {n} line(s) at {r.name}"))
    new_pairs = new_product_sites_from_alloc(alloc)
    pairs: dict[tuple, dict] = {}
    for _, g in alloc.groupby("product_id"):
        losers, gainers = g[g.change < -1], g[g.change > 1]
        gain = gainers.change.sum()
        if not gain:
            continue
        for lo in losers.itertuples():
            for ga in gainers.itertuples():
                p = pairs.setdefault((lo.site_id, ga.site_id), dict(bottles=0.0, products=0, new_q=0))
                p["bottles"] += -lo.change * ga.change / gain
                p["products"] += 1
                p["new_q"] += int((ga.product_id, ga.site_id) in new_pairs)
    for (src, dst), p in sorted(pairs.items(), key=lambda kv: -kv[1]["bottles"]):
        rows.append(dict(type="Volume transfer", from_site=src, to_site=dst, bottles=p["bottles"], products=p["products"],
                         new_qualifications=p["new_q"],
                         one_off_eur=inst.transfer_cost_per_bottle * p["bottles"] + inst.qualification_cost * p["new_q"],
                         description=f"Move {p['products']} product(s) from {name.get(src, src)} to {name.get(dst, dst)}"))
    cols = ["project_id", "type", "from_site", "from_name", "to_site", "to_name", "bottles", "products",
            "new_qualifications", "one_off_eur", "description"]
    if not rows:
        return pd.DataFrame(columns=cols)
    df = pd.DataFrame(rows)
    df["from_name"] = df.from_site.map(name).fillna("")
    df["to_name"] = df.to_site.map(name).fillna("")
    df.insert(0, "project_id", [f"PRJ_{i:03d}" for i in range(1, len(df) + 1)])
    return df[cols]


def new_product_sites_from_alloc(alloc: pd.DataFrame) -> set[tuple[str, str]]:
    """(product, site) pairs with no volume today and volume in the scenario."""
    a = alloc[(alloc.bottles_before <= 0) & (alloc.bottles_after > 0)]
    return set(zip(a.product_id, a.site_id))


def write_results(ctx: dict, out_dir: Path) -> dict:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    base, scen, inst, data = ctx["baseline"], ctx["solution"], ctx["instance"], ctx["data"]
    tables = {
        "SUMMARY": summary_table(ctx),
        "SAVINGS_BY_LEVER": savings_table(base, scen),
        "SITES": site_table(base, scen, inst, data),
        "LINES": line_table(base, scen, inst),
        "ALLOCATION": allocation_table(base, scen, inst, data),
        "PROJECTS": None,
        "FLOWS": flow_table(scen, inst, data),
        "CONSTRAINTS": ctx["constraints"],
    }
    tables["PROJECTS"] = projects_table(tables["SITES"], tables["ALLOCATION"], inst)
    if inst.dc is not None:
        tables["DCS"] = dc_table(base, scen, inst)
    if inst.greenfield is not None:
        g = inst.greenfield.copy()
        g["opened"] = g.site_id.map(scen.o).fillna(0).astype(int)
        lines = inst.lines[inst.lines.site_id.isin(g.site_id)]
        g["modules_built"] = g.site_id.map(lines.assign(a=lines.line_id.map(scen.u).fillna(0)).groupby("site_id").a.sum())
        g["volume_after"] = g.site_id.map(scen.x.groupby("site_id").bottles.sum()).fillna(0.0)
        notes = inst.greenfield_notes if inst.greenfield_notes is not None else pd.DataFrame()
        tables["GREENFIELD"] = pd.concat([g, notes.rename(columns={"key": "location_id"})], ignore_index=True)
    if ctx.get("model_card") is not None:
        tables["MODEL"] = ctx["model_card"]
    if ctx.get("alternatives") is not None and len(ctx["alternatives"]):
        tables["ALTERNATIVES"] = ctx["alternatives"]
    if len(inst.exclusions):
        tables["EXCLUSIONS"] = inst.exclusions
    xlsx = out_dir / "results.xlsx"
    with pd.ExcelWriter(xlsx, engine="openpyxl") as xw:
        for name, df in tables.items():
            _write(xw, name, df, widths={"item": 46, "value": 60, "note": 80} if name == "SUMMARY" else None)
        if ctx["stamp"] == NOT_VALIDATED:
            ws = xw.sheets["SUMMARY"]
            ws.insert_rows(1)
            ws["A1"] = f"{NOT_VALIDATED} — results for demonstration only (run with --allow-not-ready)"
            ws["A1"].font = Font(bold=True, color="C00000", size=14)
    snap = out_dir / "constraints_snapshot.yaml"
    if ctx.get("register_path") and Path(ctx["register_path"]).resolve() != snap.resolve():
        shutil.copyfile(ctx["register_path"], snap)
    js = {name.lower(): df.replace({np.nan: None}).to_dict("records") for name, df in tables.items()}
    js["scenario"], js["stamp"] = ctx["scenario"], ctx["stamp"]
    js["run_id"], js["parent_run_id"] = ctx.get("run_id"), ctx.get("parent_run_id")
    js["scenario_label"] = ctx.get("scenario_label", ctx["scenario"])
    js["scenario_description"] = ctx.get("scenario_description", "")
    js["variant"], js["run_at"] = ctx.get("variant", "best"), ctx["run_at"]
    (out_dir / "results.json").write_text(json.dumps(js, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    return dict(xlsx=xlsx, json=out_dir / "results.json", tables=tables)
