"""P4 entry point: optimise the bottling footprint and write the scenario results.

Usage (from the repo root, after ingestion, quality and the model review):
    python -m backend.optimization.run
    python -m backend.optimization.run --scenario no_closure_limit
    python -m backend.optimization.run --constraints config/my_scenario_constraints.yaml --scenario my_scenario
    python -m backend.optimization.run --allow-not-ready      # demo only: results stamped NOT VALIDATED DATA

Steps
1. Model review (backend.model.run): data quality + constraint feasibility → READINESS.
   The run refuses to start while READINESS is NO, unless --allow-not-ready.
2. Instance: unit costs (backend.model.costs.unit_costs), validated constraints only.
3. Baseline scenario: today's allocation costed with the optimisation's objective; it must match
   backend.model.costs.baseline_cost() within the tolerance of config/optimisation.yaml.
4. Optimisation (Pyomo + HiGHS), settings in config/optimisation.yaml.
5. Outputs: data/scenarios/<scenario>/results.xlsx + results.json + constraints_snapshot.yaml.
"""
from __future__ import annotations

import argparse
import json
import time
from datetime import datetime
from pathlib import Path

import pandas as pd
import yaml

from backend.model.constraints import DEFAULT_PATH as DEFAULT_REGISTER
from backend.model.io import ROOT
from backend.model.run import run as model_review

from .model import baseline_solution, build_instance, build_model, solve
from .results import NOT_VALIDATED, write_results

DEFAULT_XLSX = ROOT / "data" / "consolidated" / "consolidated.xlsx"
DEFAULT_CFG = ROOT / "config" / "optimisation.yaml"


class NotReady(RuntimeError):
    """The data or the constraints are not ready: the optimisation refuses to run."""


def load_config(path: Path | str = DEFAULT_CFG) -> dict:
    return yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}


def not_ready_reasons(review: dict, xlsx: Path) -> list[str]:
    reasons = []
    if review["quality_status"] == "blocking":
        qa = json.loads(Path(xlsx).with_name("qa_report.json").read_text(encoding="utf-8"))
        f = pd.DataFrame(qa.get("findings", []))
        f = f[f.severity == "blocking"] if len(f) else f
        reasons.append(f"Data quality is BLOCKING: {len(f)} blocking finding(s) in VALIDATION_LOG")
        for (cid, title), g in (f.groupby(["check_id", "check_title"]) if len(f) else []):
            reasons.append(f"  - {cid} {title}: {len(g)} (e.g. {', '.join(g.key.astype(str).head(3))})")
    elif review["quality_status"] == "unknown":
        reasons.append("Quality report not found: run python -m backend.quality.run")
    cf = review["compiled"].findings
    cf = cf[cf.severity == "blocking"] if len(cf) else cf
    if len(cf):
        reasons.append(f"Constraints: {len(cf)} blocking issue(s) (CONSTRAINT_CHECKS)")
        for _, r in cf.head(5).iterrows():
            reasons.append(f"  - {r.constraint_id} {r.key}: {r.message}")
    return reasons


def run(scenario: str | None = None, xlsx: Path | str = DEFAULT_XLSX, register_path: Path | str | None = None,
        allow_not_ready: bool = False, cfg: dict | None = None, out_root: Path | str | None = None,
        model_dir: Path | str | None = None) -> dict:
    t0 = time.time()
    cfg = cfg or load_config()
    xlsx = Path(xlsx)
    register_path = Path(register_path) if register_path else DEFAULT_REGISTER
    scenario = scenario or cfg.get("scenario", {}).get("default_name", "base")
    out_root = Path(out_root) if out_root else ROOT / cfg.get("scenario", {}).get("output_dir", "data/scenarios")
    model_dir = Path(model_dir) if model_dir else ROOT / "data" / "model"

    # 1. gate
    review = model_review(xlsx, out_dir=model_dir, register_path=register_path)
    if review["ready"]:
        stamp = "VALIDATED DATA (READINESS = YES)"
    else:
        reasons = not_ready_reasons(review, xlsx)
        if not allow_not_ready:
            raise NotReady("The optimisation refuses to run: READINESS = NO in data/model/model_review.xlsx.\n"
                           + "\n".join(reasons)
                           + "\nResolve these points (or, for a demo only, pass --allow-not-ready).")
        stamp = NOT_VALIDATED

    # 2. instance — nothing is filled in silently
    data, comp, uc = review["data"], review["compiled"], review["unit_costs"]
    inst = build_instance(data, comp, uc)
    if len(inst.exclusions) and stamp != NOT_VALIDATED:
        raise NotReady("READINESS = YES but some inputs needed by the optimisation are missing "
                       f"({len(inst.exclusions)} item(s), e.g. {inst.exclusions.head(3).to_dict('records')}). "
                       "They must be provided, not guessed.")

    # 3. baseline scenario and consistency check
    zero = float(cfg.get("zero_tolerance_bottles", 1.0))
    base = baseline_solution(inst, review["baseline"].fg_flows, zero)
    ref = float(review["baseline"].totals.set_index("component").eur_known_sites["TOTAL"])
    complete = bool(review["baseline"].by_site.complete.all())
    tol = float(cfg.get("baseline_check_tolerance", 0.01))
    rel = (base.objective - ref) / ref if complete and ref else float("nan")
    check = dict(model=base.objective, reference=ref if complete else float("nan"), rel_diff=rel, tolerance=tol,
                 result=("PASS" if abs(rel) <= tol else "FAIL") if complete else "NOT CHECKABLE")

    # 4. optimisation
    m = build_model(inst, capex_counts=tuple(cfg.get("max_capex_counts", ("closures", "transfers", "options"))))
    sol = solve(m, inst, cfg.get("solver", {}), zero)

    # 5. outputs
    ctx = dict(scenario=scenario, run_at=datetime.now().strftime("%Y-%m-%d %H:%M"), stamp=stamp, data=data,
               instance=inst, baseline=base, solution=sol, baseline_check=check, solver_cfg=cfg.get("solver", {}),
               constraints=comp.impact, register_path=register_path, run_seconds=time.time() - t0)
    out = write_results(ctx, out_root / scenario)
    ctx["run_seconds"] = time.time() - t0
    return {**ctx, **out, "out_dir": out_root / scenario}


def main(argv=None):
    ap = argparse.ArgumentParser(description="Bottling footprint optimisation (Pyomo + HiGHS)")
    ap.add_argument("--scenario", default=None, help="scenario name (output folder under data/scenarios)")
    ap.add_argument("--xlsx", default=str(DEFAULT_XLSX))
    ap.add_argument("--constraints", default=None, help="constraint register to use (default config/constraints.yaml)")
    ap.add_argument("--allow-not-ready", action="store_true",
                    help="demo only: run even if READINESS = NO; results are stamped NOT VALIDATED DATA")
    ap.add_argument("--time-limit", type=float, default=None, help="override solver.time_limit_s")
    ap.add_argument("--mip-gap", type=float, default=None, help="override solver.mip_gap")
    args = ap.parse_args(argv)
    cfg = load_config()
    if args.time_limit:
        cfg.setdefault("solver", {})["time_limit_s"] = args.time_limit
    if args.mip_gap:
        cfg.setdefault("solver", {})["mip_gap"] = args.mip_gap
    try:
        res = run(args.scenario, args.xlsx, args.constraints, args.allow_not_ready, cfg)
    except NotReady as e:
        print(str(e))
        raise SystemExit(2)
    print(f"Scenario '{res['scenario']}' — {res['stamp']}")
    print(f"Results: {Path(res['xlsx']).relative_to(ROOT) if Path(res['xlsx']).is_relative_to(ROOT) else res['xlsx']}")
    s = res["tables"]["SUMMARY"]
    for _, r in s[s.item != ""].iterrows():
        v = r["value"]
        if isinstance(v, float):
            v = f"{v:.2%}" if ("%" in r["item"] or "gap" in r["item"].lower()) else \
                f"{v:,.2f}" if abs(v) < 100 else f"{v:,.0f}"
        print(f"  {r['item']:46s} {v}")


if __name__ == "__main__":
    main()
