"""Sensitivity analysis: re-solve a scenario with one assumption changed at a time (config/sensitivities.yaml).

Changes are applied in memory to the solver-ready instance (built from costs.unit_costs()); the consolidated data
and the register are never modified. Today's (baseline) cost is re-costed with the same change, so each case's
savings are measured against a comparable baseline. Near-optimal alternatives are not searched here (one solve
per case). Output: data/scenarios/<scenario>/sensitivity.xlsx + sensitivity.json.

Usage:
    python -m backend.optimization.sensitivity                    # scenario set in config/sensitivities.yaml
    python -m backend.optimization.sensitivity --scenario bold
"""
from __future__ import annotations

import argparse
import json
import tempfile
import time
from dataclasses import replace
from pathlib import Path

import numpy as np
import pandas as pd
import yaml

from backend.model.io import ROOT
from backend.model.run import run as model_review
from backend.paths import data_path

from . import library
from .model import Instance, baseline_solution, build_instance, build_model, is_reproducible, solve
from .results import _write, one_off_transfers
from .run import DEFAULT_REGISTER, DEFAULT_XLSX, NotReady, effective_register, load_config, load_scenarios

DEFAULT_CFG = ROOT / "config" / "sensitivities.yaml"
MULTIPLIERS = {"transfer_cost_per_bottle", "qualification_cost", "fg_transport", "bulk_transport", "site_fixed", "line_fixed",
               "closure_cost", "variable_conversion", "dry_goods"}
ABSOLUTE = {"max_line_utilisation"}


def apply_changes(inst: Instance, changes: dict) -> Instance:
    bad = set(changes) - MULTIPLIERS - ABSOLUTE
    if bad:
        raise ValueError(f"unknown sensitivity parameter(s): {sorted(bad)} (allowed: {sorted(MULTIPLIERS | ABSOLUTE)})")
    sites, lines, pairs, fg = inst.sites.copy(), inst.lines.copy(), inst.pairs.copy(), inst.fg.copy()
    limits, tc, qc = dict(inst.limits), inst.transfer_cost_per_bottle, inst.qualification_cost
    for k, v in changes.items():
        v = float(v)
        if k == "transfer_cost_per_bottle":
            tc *= v
        elif k == "qualification_cost":
            qc *= v
        elif k == "fg_transport":
            fg["fg_eur_per_bottle"] *= v
        elif k == "bulk_transport":
            pairs["bulk"] *= v
        elif k == "variable_conversion":
            pairs["variable_conversion"] *= v
        elif k == "dry_goods":
            pairs["dry_goods"] *= v
        elif k == "site_fixed":
            sites["fixed_cost_eur"] *= v
        elif k == "line_fixed":
            lines["fixed_cost_eur"] *= v
        elif k == "closure_cost":
            sites["closure_cost_eur"] *= v
            sites["closure_annualised_eur"] *= v
        elif k == "max_line_utilisation":
            if not 0 < v <= 1:
                raise ValueError("max_line_utilisation must be in (0, 1]")
            limits["max_line_utilisation"] = v
    return replace(inst, sites=sites, lines=lines, pairs=pairs, fg=fg, limits=limits, transfer_cost_per_bottle=tc,
                   qualification_cost=qc)


def run_sensitivity(scenario: str | None = None, xlsx: Path | str = DEFAULT_XLSX, cfg_path: Path | str = DEFAULT_CFG,
                    out_root: Path | str | None = None, opt_cfg: dict | None = None, cases: list | None = None) -> dict:
    scfg = yaml.safe_load(Path(cfg_path).read_text(encoding="utf-8")) or {}
    scenario = scenario or scfg.get("scenario", "opti")
    cases = cases if cases is not None else scfg.get("cases", [])
    opt_cfg = opt_cfg or load_config()
    out_root = Path(out_root) if out_root else data_path(opt_cfg.get("scenario", {}).get("output_dir", "data/scenarios"))
    # the analysis is attached to a run of the library: a run id, or the newest run of a scenario name
    run_dir = library.resolve(out_root, scenario)
    if run_dir is not None:
        scenario = str((library.read_meta(run_dir) or {}).get("scenario", scenario))
    overrides = (load_scenarios().get(scenario) or {}).get("overrides", {})
    zero = float(opt_cfg.get("zero_tolerance_bottles", 1.0))
    with tempfile.TemporaryDirectory() as tmp:
        register = effective_register(DEFAULT_REGISTER, overrides, Path(tmp) / "register.yaml")
        review = model_review(xlsx, out_dir=Path(tmp) / "review", register_path=register)
        if not review["ready"]:
            raise NotReady("The sensitivity analysis refuses to run: READINESS = NO (see data/model/model_review.xlsx).")
        inst0 = build_instance(review["data"], review["compiled"], review["unit_costs"],
                               min_new_volume=opt_cfg.get("min_volume_new_product_site", 0.0))
        if len(inst0.exclusions):
            raise NotReady("Inputs needed by the optimisation are missing — see the model review.")
    names = review["data"]["sites"].set_index("site_id").name.str.replace("Arventis ", "", regex=False)
    rows, ref_closed = [], None
    for case in cases:
        t0 = time.time()
        inst = apply_changes(inst0, case.get("changes") or {})
        base = baseline_solution(inst, review["baseline"].fg_flows, zero)
        sol = solve(build_model(inst), inst, opt_cfg.get("solver", {}), zero)
        closed = sorted(sol.o.index[sol.o == 0])
        if ref_closed is None:
            ref_closed = set(closed)
        closures = float((inst.sites.set_index("site_id").closure_cost_eur * (1 - sol.o)).sum())
        transfers = one_off_transfers(sol, inst)
        rec_base = base.objective - base.costs["closure_annualised"] - base.costs["transfer_annualised"]
        rec_scen = sol.objective - sol.costs["closure_annualised"] - sol.costs["transfer_annualised"]
        rows.append(dict(
            case=case["name"], changes=json.dumps(case.get("changes") or {}), baseline_cost_eur=base.objective,
            scenario_cost_eur=sol.objective, savings_eur=base.objective - sol.objective,
            savings_pct=(base.objective - sol.objective) / base.objective, one_off_eur=closures + transfers,
            payback_years=(closures + transfers) / (rec_base - rec_scen) if rec_base > rec_scen else np.nan,
            sites_closed=len(closed), closed_sites=", ".join(names.get(s, s) for s in closed) or "-",
            also_closed_vs_reference=", ".join(names.get(s, s) for s in sorted(set(closed) - ref_closed)) or "-",
            kept_open_vs_reference=", ".join(names.get(s, s) for s in sorted(ref_closed - set(closed))) or "-",
            volume_moved_bottles=float(sol.t.bottles.sum()), solver_status=sol.status, mip_gap=sol.gap,
            reproducible=is_reproducible(sol), seconds=round(time.time() - t0, 1)))
        print(f"  {case['name']:36s} savings {rows[-1]['savings_pct']:6.1%}  closures {len(closed):2d}  "
              f"({rows[-1]['seconds']:.0f} s)")
    df = pd.DataFrame(rows)
    # how often each site is closed across the cases: "always" = robust decision, "sometimes" = swing site
    counts: dict[str, int] = {}
    for cs in df.closed_sites:
        for n in [x for x in cs.split(", ") if x and x != "-"]:
            counts[n] = counts.get(n, 0) + 1
    robust = pd.DataFrame([dict(site=n, closed_in_cases=c, cases=len(df), share=c / len(df),
                                verdict="closed in every case" if c == len(df) else "swing site")
                           for n, c in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))])
    out_dir = run_dir if run_dir is not None else out_root / library.new_run_id(out_root, f"{scenario}-sensitivity")
    out_dir.mkdir(parents=True, exist_ok=True)
    meta = dict(scenario=scenario, run_at=time.strftime("%Y-%m-%d %H:%M"),
                note="One assumption changed per case; today's cost re-costed with the same change.")
    with pd.ExcelWriter(out_dir / "sensitivity.xlsx", engine="openpyxl") as xw:
        _write(xw, "SENSITIVITY", df)
        _write(xw, "SITE_ROBUSTNESS", robust)
        _write(xw, "README", pd.DataFrame([dict(item=k, value=v) for k, v in meta.items()]))
    (out_dir / "sensitivity.json").write_text(json.dumps(
        {**meta, "cases": df.replace({np.nan: None}).to_dict("records"), "site_robustness": robust.to_dict("records")}, ensure_ascii=False, indent=1, default=str),
        encoding="utf-8")
    return dict(table=df, robustness=robust, out_dir=out_dir, **meta)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Sensitivity analysis of a scenario")
    ap.add_argument("--scenario", default=None)
    ap.add_argument("--xlsx", default=str(DEFAULT_XLSX))
    args = ap.parse_args(argv)
    try:
        res = run_sensitivity(args.scenario, args.xlsx)
    except NotReady as e:
        print(str(e))
        raise SystemExit(2) from None
    print(f"Sensitivity of '{res['scenario']}': {Path(res['out_dir']) / 'sensitivity.xlsx'}")


if __name__ == "__main__":
    main()
