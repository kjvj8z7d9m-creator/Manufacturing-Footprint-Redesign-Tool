"""Center of Gravity run (step 11): python -m backend.location.run

Usage (from the repo root; needs the consolidated Excel — demand + markets only — and the benchmark workbook):
    python -m backend.location.run                       # full cost, number of sites chosen by the solver
    python -m backend.location.run --n-sites 6           # number of sites imposed
    python -m backend.location.run --transport-only --n-sites 6   # classic demand-weighted CoG (sanity check)
    python -m demo_data_generator.benchmarks             # (once) fictional benchmark workbook for the demo

Steps
1. Benchmarks: import + validation (config/benchmarks.yaml). The run refuses to start on a blocking finding.
2. Instance: candidates generated from the benchmark locations, demand by market country, transport lanes.
   Incomplete inputs are left out and listed (EXCLUSIONS) — never filled.
3. Model (Pyomo + HiGHS, deterministic settings of config/center_of_gravity.yaml), solve.
4. Outputs: data/center_of_gravity/<run_id>/results.xlsx + results.json.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import time
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

from backend.model.io import load_consolidated
from backend.optimization.model import write_lp
from backend.optimization.run import solver_version
from backend.paths import data_dir, data_path, sub

from . import benchmarks as bm
from .cog import COMPONENT_LABELS, COMPONENTS, build_instance, build_model, load_config, solve

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_XLSX = sub(data_dir(), "consolidated") / "consolidated.xlsx"
SETTING_KEYS = ("archetype", "n_sites", "min_sites", "max_sites", "transport_only", "candidate_regions",
                "candidate_countries", "by_category", "inbound_bulk", "max_utilisation")
HEADER_FILL = PatternFill("solid", fgColor="1F3864")
RUN_ID_RE = re.compile(r"^[A-Za-z0-9_.-]+$")


class NotReady(RuntimeError):
    """Benchmarks or demand not usable: the Center of Gravity refuses to run."""


def demand_fingerprint(data) -> str:
    h = hashlib.sha256()
    for t in ("demand", "markets", "products"):
        h.update(t.encode())
        h.update(data[t].drop(columns=["comment"], errors="ignore").to_csv(index=False).encode())
    return h.hexdigest()


def _sources_used(b: bm.Benchmarks, inst) -> pd.DataFrame:
    c = inst.candidates
    arch = inst.settings.get("archetype", "bottling")
    sel = {
        "locations": b["locations"][b["locations"].location_id.isin(c.location_id)],
        "labour": b["labour"][b["labour"].country.isin(c.country)],
        "energy": b["energy"][b["energy"].country.isin(c.country)],
        "real_estate": b["real_estate"][b["real_estate"].country.isin(c.country)],
        "site_archetypes": b["site_archetypes"][b["site_archetypes"].archetype == arch],
        "operating_norms": b["operating_norms"][b["operating_norms"].archetype == arch],
        "logistics": b["logistics"][b["logistics"].region.isin(c.region)
                                    | (b["logistics"].flow_type == "bulk") & bool(inst.settings.get("inbound_bulk"))],
    }
    rows = []
    for t, df in sel.items():
        key = list(bm.TABLES[t].key)
        for _, r in df.iterrows():
            rows.append(dict(table=t, key="|".join("" if pd.isna(r[k]) else str(r[k]) for k in key), source=r.source,
                             year=r.year, currency=r.currency, confidence=r.confidence))
    return pd.DataFrame(rows, columns=["table", "key", "source", "year", "currency", "confidence"])


def _new_run_id(out_root: Path, s: dict) -> str:
    mode = "transport_only" if s.get("transport_only") else "full_cost"
    n = f"n{int(s['n_sites'])}" if s.get("n_sites") not in (None, "") else "nfree"
    base = f"{datetime.now():%Y%m%d-%H%M%S}_{mode}_{n}"
    rid, i = base, 2
    while (out_root / rid).exists():
        rid, i = f"{base}-{i}", i + 1
    return rid


def run(overrides: dict | None = None, xlsx: Path | str = DEFAULT_XLSX, benchmarks_path: Path | str | None = None,
        cfg: dict | None = None, out_root: Path | str | None = None, run_id: str | None = None,
        bench_cfg: dict | None = None) -> dict:
    t0 = time.time()
    cfg = dict(cfg or load_config())
    for k, v in (overrides or {}).items():
        if v is not None:
            cfg[k] = v
    settings = {k: cfg.get(k) for k in SETTING_KEYS}
    settings["annualisation"] = cfg.get("annualisation", {})
    out_root = Path(out_root) if out_root else data_path(cfg.get("output_dir", "data/center_of_gravity"))

    # 1. benchmarks (gate)
    b = bm.load_benchmarks(benchmarks_path, bench_cfg)
    if b.status == "blocking":
        lines = [f"  - {f.check_id} {f.table} {f.key} {f.field}: {f.message}" for f in b.blocking[:15]]
        raise NotReady(f"The Center of Gravity refuses to run: the benchmark workbook {b.path} has "
                       f"{len(b.blocking)} blocking finding(s).\n" + "\n".join(lines)
                       + "\nCheck it with: python -m backend.location.benchmarks --check")
    xlsx = Path(xlsx)
    if not xlsx.exists():
        raise NotReady(f"Consolidated Excel not found ({xlsx}): run the data pipeline first (demand by market).")
    data = load_consolidated(xlsx)

    # 2. instance
    try:
        inst = build_instance(b, data, settings | {"annualisation": settings["annualisation"]})
    except ValueError as e:
        raise NotReady(str(e)) from e

    # 3. model + solve
    try:
        m = build_model(inst)
        model_hash = write_lp(m, None)
        sol = solve(m, inst, cfg.get("solver", {}))
    except (ValueError, RuntimeError) as e:
        raise NotReady(f"The Center of Gravity cannot run with these settings: {e}") from e

    # 4. outputs
    run_id = run_id or _new_run_id(out_root, settings)
    if not RUN_ID_RE.match(run_id):
        raise ValueError(f"invalid run id '{run_id}'")
    out_dir = out_root / run_id
    tables = _tables(sol, inst, b, data, settings, cfg, run_id, model_hash, time.time() - t0)
    out = _write(tables, out_dir)
    return dict(run_id=run_id, out_dir=out_dir, solution=sol, instance=inst, tables=tables, **out)


def _tables(sol, inst, b, data, settings, cfg, run_id, model_hash, secs) -> dict[str, pd.DataFrame]:
    total_vol = float(inst.groups.bottles.sum())
    total = sum(sol.costs.values())
    ann = inst.annualisation
    transport_only = bool(settings.get("transport_only"))
    sites = sol.sites
    summary = [
        ("Run", run_id, ""),
        ("Run at", datetime.now().strftime("%Y-%m-%d %H:%M"), ""),
        ("Mode", "transport only (classic CoG)" if transport_only else "full cost (facility location)",
         "transport-only: objective = transport; capacity not modelled; costs below are implied" if transport_only else ""),
        ("Archetype", settings.get("archetype"), ""),
        ("Number of sites", "imposed" if settings.get("n_sites") not in (None, "") else "free",
         f"n = {settings.get('n_sites')}" if settings.get("n_sites") not in (None, "")
         else f"min {settings.get('min_sites')}, max {settings.get('max_sites') or 'no limit'}"),
        ("Sites opened", int(len(sites)), ", ".join(f"{r.city} ({r.country})" for r in sites.itertuples())),
        ("Candidates", int(len(inst.candidates)), f"{int((inst.exclusions.item == 'candidate').sum())} location(s) left out"),
        ("Demand served (bottles)", total_vol, f"{len(inst.groups)} demand group(s), {inst.groups.country.nunique()} countries"),
        ("Total annual cost (EUR)", total, ""),
        ("Cost per bottle (EUR)", total / total_vol if total_vol else np.nan, ""),
        ("Objective (EUR)", sol.objective, "transport only" if transport_only else "= total annual cost"),
        ("One-off capex of the footprint (EUR)", float(sites.one_off_capex_eur.sum()), "site capex + modules"),
        ("Annualisation factor", ann["factor"], f"{ann['method']}, WACC {ann['wacc']}, {ann['years']:g} years"
         + (" — ASSUMPTION (config/center_of_gravity.yaml)" if ann["assumption"] else " — consolidated parameters")),
        ("Max utilisation of modules", settings.get("max_utilisation"), "config/center_of_gravity.yaml (assumption)"),
        ("Solver status", sol.status, ""),
        ("MIP gap", sol.gap, f"target {cfg.get('solver', {}).get('mip_gap')}"),
        ("Solve time (s)", round(sol.seconds, 2), ""),
        ("Run time (s)", round(secs, 2), ""),
        ("Reproducible", "yes" if sol.status == "optimal" else "NOT GUARANTEED",
         "stopped on the MIP gap" if sol.status == "optimal" else "stopped by the clock"),
        ("Benchmark status", b.status, f"{len(b.findings)} finding(s)"),
        ("Fingerprint: benchmarks", b.fingerprint, b.path),
        ("Fingerprint: demand", demand_fingerprint(data), "demand + markets + products of the consolidated Excel"),
        ("Fingerprint: model", model_hash, "SHA-256 of the LP file"),
        ("Fingerprint: solver", f"{solver_version()} · seed {cfg.get('solver', {}).get('random_seed', 0)}", ""),
    ]
    costs = pd.DataFrame([dict(component=k, label=COMPONENT_LABELS[k], eur=sol.costs[k],
                               eur_per_bottle=sol.costs[k] / total_vol if total_vol else np.nan,
                               share=sol.costs[k] / total if total else np.nan) for k in COMPONENTS])
    costs = pd.concat([costs, pd.DataFrame([dict(component="TOTAL", label="Total", eur=total,
                                                 eur_per_bottle=total / total_vol if total_vol else np.nan, share=1.0)])],
                      ignore_index=True)
    site_cols = ["location_id", "city", "country", "region", "lat", "lon", "modules", "modules_note",
                 "module_capacity_bottles", "capacity_bottles", "volume_bottles", "utilisation", "markets_served",
                 *COMPONENTS, "total_eur", "cost_eur_per_bottle", "one_off_capex_eur", "lead_time_months",
                 "confidence", "source"]
    a_cols = ["location_id", "site_city", "site_country", "site_lat", "site_lon", "group_id", "country",
              "country_name", "market_region", *[c for c in ("category", "distillery_id") if c in sol.assignment],
              "market_lat", "market_lon", "bottles", "km", "outbound_eur_per_bottle", "inbound_eur_per_bottle",
              "transport_outbound_eur", "transport_inbound_eur"]
    cand = inst.candidates.copy()
    cand["opened"] = cand.location_id.map(sol.open).fillna(0).astype(int)
    st = [dict(setting=k, value=json.dumps(v) if isinstance(v, (list, dict)) else v) for k, v in settings.items()]
    st += [dict(setting=f"solver.{k}", value=v) for k, v in (cfg.get("solver") or {}).items()]
    assumptions = [dict(item=f"annualisation.{k}", value=ann[k], origin=ann["origin"][k]) for k in ("method", "wacc", "years")]
    assumptions += [dict(item="max_utilisation", value=settings.get("max_utilisation"),
                         origin="config/center_of_gravity.yaml (assumption)"),
                    dict(item="market coordinates", value="one point per country",
                         origin="config/reference/countries.csv"),
                    dict(item="benchmarks", value="generic, not client data", origin=b.path)]
    return {
        "SUMMARY": pd.DataFrame(summary, columns=["item", "value", "note"]),
        "COSTS": costs,
        "SITES": sites[site_cols],
        "ASSIGNMENT": sol.assignment[a_cols].sort_values(["location_id", "bottles"], ascending=[True, False]),
        "CANDIDATES": cand,
        "SETTINGS": pd.DataFrame(st, columns=["setting", "value"]),
        "ASSUMPTIONS": pd.DataFrame(assumptions),
        "SOURCES": _sources_used(b, inst),
        "EXCLUSIONS": inst.exclusions,
        "BENCHMARK_FINDINGS": b.findings_df,
    }


def _write(tables: dict[str, pd.DataFrame], out_dir: Path) -> dict:
    from backend.api.store import records

    out_dir.mkdir(parents=True, exist_ok=True)
    xlsx = out_dir / "results.xlsx"
    with pd.ExcelWriter(xlsx, engine="openpyxl") as w:
        for name, df in tables.items():
            df.to_excel(w, sheet_name=name, index=False)
            ws = w.sheets[name]
            for j, col in enumerate(df.columns, start=1):
                c = ws.cell(1, j)
                c.font, c.fill = Font(bold=True, color="FFFFFF"), HEADER_FILL
                ws.column_dimensions[get_column_letter(j)].width = max(12, min(40, len(str(col)) + 4))
            ws.freeze_panes = "A2"
    js = {k.lower(): records(v) for k, v in tables.items()}
    s = tables["SUMMARY"].set_index("item").value
    js["run_id"], js["run_at"] = s["Run"], s["Run at"]
    path = out_dir / "results.json"
    path.write_text(json.dumps(js, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    return dict(xlsx=xlsx, json=path)


# --------------------------------------------------------------------------- #
# Dashboard jobs: a compact settings spec → CLI arguments (validated, nothing else is passed through)
# --------------------------------------------------------------------------- #
def job_args(spec: str | None) -> list[str]:
    """'n_sites=6;transport_only=1;archetype=bottling' → ['--n-sites', '6', '--transport-only', '--archetype', 'bottling']."""
    args: list[str] = []
    for part in [p for p in (spec or "").split(";") if p.strip()]:
        k, _, v = part.partition("=")
        k, v = k.strip(), v.strip()
        if k == "n_sites":
            if v and not v.isdigit():
                raise ValueError(f"n_sites must be an integer, got '{v}'")
            if v:
                args += ["--n-sites", v]
        elif k == "transport_only":
            if v.lower() in ("1", "true", "yes"):
                args.append("--transport-only")
        elif k == "archetype":
            if v not in bm.ARCHETYPES:
                raise ValueError(f"archetype must be one of {bm.ARCHETYPES}")
            args += ["--archetype", v]
        else:
            raise ValueError(f"unknown Center of Gravity setting '{k}' (n_sites, transport_only, archetype)")
    return args


def main(argv=None):
    ap = argparse.ArgumentParser(description="Center of Gravity: ideal footprint from demand + benchmarks")
    ap.add_argument("--n-sites", type=int, default=None, help="impose the number of sites")
    ap.add_argument("--transport-only", action="store_true", help="classic demand-weighted CoG (needs --n-sites)")
    ap.add_argument("--archetype", default=None, choices=bm.ARCHETYPES)
    ap.add_argument("--min-sites", type=int, default=None)
    ap.add_argument("--max-sites", type=int, default=None)
    ap.add_argument("--regions", default=None, help="candidate regions, ';'-separated (countries.csv regions)")
    ap.add_argument("--by-category", action="store_true", help="split the demand by product category")
    ap.add_argument("--inbound-bulk", action="store_true", help="add inbound bulk from the fixed distilleries")
    ap.add_argument("--xlsx", default=str(DEFAULT_XLSX))
    ap.add_argument("--benchmarks", default=None, help="benchmark workbook (default config/benchmarks.yaml: path)")
    ap.add_argument("--run-id", default=None)
    a = ap.parse_args(argv)
    ov = dict(n_sites=a.n_sites, archetype=a.archetype, min_sites=a.min_sites, max_sites=a.max_sites,
              transport_only=True if a.transport_only else None, by_category=True if a.by_category else None,
              inbound_bulk=True if a.inbound_bulk else None,
              candidate_regions=[r.strip() for r in a.regions.split(";")] if a.regions else None)
    try:
        res = run(ov, a.xlsx, a.benchmarks, run_id=a.run_id)
    except NotReady as e:
        print(str(e))
        raise SystemExit(2) from None
    print(f"Center of Gravity — results: {res['xlsx']}")
    for _, r in res["tables"]["SUMMARY"].iterrows():
        if str(r["item"]).startswith("Fingerprint"):
            continue
        v = r["value"]
        if isinstance(v, float):
            v = f"{v:,.4f}" if abs(v) < 10 else f"{v:,.0f}"
        print(f"  {r['item']:38s} {v}   {r['note']}")
    print("  Cost split:")
    for _, r in res["tables"]["COSTS"].iterrows():
        print(f"    {r['label']:40s} {r['eur'] / 1e6:10.1f} M EUR  {r['eur_per_bottle']:.4f} EUR/btl")
    print("  Sites:")
    for _, r in res["tables"]["SITES"].iterrows():
        print(f"    {r['location_id']:9s} {r['city']:18s} {r['modules']:3d} modules  {r['volume_bottles'] / 1e6:7.1f} M btl "
              f"util {r['utilisation']:.0%}  {r['cost_eur_per_bottle']:.3f} EUR/btl")


if __name__ == "__main__":
    main()
