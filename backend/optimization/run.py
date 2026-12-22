"""P4 entry point: optimise the bottling footprint and write the scenario results.

Usage (from the repo root, after ingestion, quality and the model review):
    python -m backend.optimization.run --all                  # the scenarios of config/scenarios.yaml
    python -m backend.optimization.run --scenario opti
    python -m backend.optimization.run --constraints config/my_scenario_constraints.yaml --scenario my_scenario
    python -m backend.optimization.run --allow-not-ready      # demo only: results stamped NOT VALIDATED DATA

Steps
1. Model review (backend.model.run): data quality + constraint feasibility → READINESS.
   The run refuses to start while READINESS is NO, unless --allow-not-ready.
2. Instance: unit costs (backend.model.costs.unit_costs), validated constraints only.
3. Baseline scenario: today's allocation costed with the optimisation's objective; it must match
   backend.model.costs.baseline_cost() within the tolerance of config/optimisation.yaml.
4. Optimisation (Pyomo + HiGHS), settings in config/optimisation.yaml.
5. Near-optimal alternatives: the best different site footprints within `alternatives.within` of the best.
6. Outputs: data/scenarios/<scenario>/results.xlsx + results.json + constraints_snapshot.yaml
   (+ alternatives/alt_<i>/ with the same files for each alternative).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import time
from dataclasses import replace
from datetime import datetime
from pathlib import Path

import pandas as pd
import yaml

from backend.model.constraints import DEFAULT_PATH as DEFAULT_REGISTER
from backend.model.costs import dc_network
from backend.model.io import ROOT
from backend.model.run import run as model_review
from backend.model.schemas import TABLES
from backend.paths import data_dir, data_path, sub

from . import library
from .model import (
    DC_COMPONENTS,
    OBJECTIVES,
    Instance,
    Solution,
    baseline_solution,
    build_instance,
    build_model,
    exclude_footprint,
    is_reproducible,
    model_card,
    solve,
    write_lp,
)
from .results import NOT_VALIDATED, write_results

DEFAULT_XLSX = sub(data_dir(), "consolidated") / "consolidated.xlsx"
DEFAULT_CFG = ROOT / "config" / "optimisation.yaml"
DEFAULT_SCENARIOS = ROOT / "config" / "scenarios.yaml"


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


def data_fingerprint(data) -> str:
    """SHA-256 of the consolidated tables (values only): same fingerprint ⇒ same input data."""
    h = hashlib.sha256()
    for name in TABLES:
        df = data[name].drop(columns=["comment"], errors="ignore")
        h.update(name.encode())
        h.update(df.to_csv(index=False).encode())
    return h.hexdigest()


def solver_version() -> str:
    try:
        import highspy
        return f"HiGHS {highspy.Highs().version()}"
    except Exception:  # noqa: BLE001
        return "HiGHS (version unknown)"


def load_scenarios(path: Path | str = DEFAULT_SCENARIOS) -> dict:
    p = Path(path)
    return (yaml.safe_load(p.read_text(encoding="utf-8")) or {}).get("scenarios", {}) if p.exists() else {}


def effective_register(base_path: Path, overrides: dict, out_path: Path) -> Path:
    """Writes the register used by a scenario: the base register with the scenario's overrides
    (status / value of existing constraints only — a scenario never invents a rule)."""
    raw = yaml.safe_load(Path(base_path).read_text(encoding="utf-8")) or {}
    ids = {c.get("id") for c in raw.get("constraints", [])}
    unknown = set(overrides or {}) - ids
    if unknown:
        raise ValueError(f"Scenario overrides unknown constraint id(s): {sorted(unknown)}")
    for c in raw.get("constraints", []):
        for k, v in (overrides or {}).get(c.get("id"), {}).items():
            if k not in ("status", "value", "min_share", "max_share"):
                raise ValueError(f"Scenario override of '{k}' on {c['id']} is not allowed (status / value only)")
            c[k] = v
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(yaml.safe_dump(raw, sort_keys=False, allow_unicode=True), encoding="utf-8")
    return out_path


def _alternatives_table(best: Solution, alts: list[Solution]) -> pd.DataFrame:
    rows = []
    best_closed = set(best.o.index[best.o == 0])
    for i, sol in enumerate([best] + alts):
        closed = set(sol.o.index[sol.o == 0])
        rows.append(dict(rank=i, name="best" if i == 0 else f"alt_{i}", annual_cost_eur=sol.objective,
                         delta_vs_best_eur=sol.objective - best.objective,
                         delta_vs_best_pct=(sol.objective - best.objective) / best.objective,
                         sites_closed=len(closed), closed_sites=", ".join(sorted(closed)),
                         also_closed_vs_best=", ".join(sorted(closed - best_closed)) or "-",
                         kept_open_vs_best=", ".join(sorted(best_closed - closed)) or "-",
                         solver_status=sol.status, mip_gap=sol.gap, reproducible=is_reproducible(sol),
                         folder="." if i == 0 else f"alternatives/alt_{i}"))
    return pd.DataFrame(rows)


# Options a consultant chooses when launching a run (dashboard form or --settings). Anything else is refused.
RUN_SETTINGS = {
    "objective": "net_of_one_offs | recurring_only",
    "allow_site_closures": "bool — false keeps every bottling site open",
    "max_site_closures": "int or null — overrides the scenario's closure cap",
    "optimise_dc": "bool — open / close DCs and re-assign markets (config/network.yaml)",
    "max_dc_closures": "int or null",
    "greenfield": "bool — the optimiser may open greenfield bottling sites (candidates from the benchmark database)",
    "max_greenfields": "int or null",
}


def check_settings(settings: dict) -> dict:
    bad = set(settings) - set(RUN_SETTINGS)
    if bad:
        raise ValueError(f"unknown run setting(s) {sorted(bad)} (allowed: {', '.join(RUN_SETTINGS)})")
    s = dict(settings)
    if "objective" in s and s["objective"] not in OBJECTIVES:
        raise ValueError(f"objective must be one of {OBJECTIVES}")
    for k in ("allow_site_closures", "optimise_dc", "greenfield"):
        if k in s and not isinstance(s[k], bool):
            raise ValueError(f"{k} must be true or false")
    for k in ("max_site_closures", "max_dc_closures", "max_greenfields"):
        if s.get(k) is not None and (not isinstance(s[k], int) or isinstance(s[k], bool) or s[k] < 0):
            raise ValueError(f"{k} must be a non-negative integer or null")
    if s.get("optimise_dc") and not network_layers().get("dc", {}).get("supported", False):
        raise ValueError("the DC layer is not supported in config/network.yaml")
    return s


def network_layers(path: Path = ROOT / "config" / "network.yaml") -> dict:
    """The chain of the reference case and which layers can be optimised (config/network.yaml)."""
    if not Path(path).exists():
        return {}
    return (yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}).get("layers", {}) or {}


def apply_settings(inst: Instance, settings: dict, data, uc, cfg: dict, comp=None) -> Instance:
    """Applies the launch options to the instance (never to the register file)."""
    limits = dict(inst.limits)
    sites = inst.sites.copy()
    if settings.get("allow_site_closures") is False:
        sites["locked_open"] = True
    if "max_site_closures" in settings:
        limits["max_closures"] = settings["max_site_closures"]
    dc = None
    excl = inst.exclusions
    if settings.get("optimise_dc"):
        dc = dc_network(data, uc, int(cfg.get("dc_candidates_per_market", 3)))
        if len(dc.gaps):
            excl = pd.concat([excl, pd.DataFrame([dict(item=f"DC layer: {g.component}", key=g.key, reason=g.message)
                                                  for g in dc.gaps.itertuples()])], ignore_index=True)
        if settings.get("max_dc_closures") is not None:
            limits["max_dc_closures"] = settings["max_dc_closures"]
    inst = replace(inst, sites=sites, limits=limits, dc=dc, exclusions=excl,
                   objective=settings.get("objective", inst.objective))
    if settings.get("greenfield"):
        from .greenfield import add_greenfield
        inst = add_greenfield(inst, data, uc, comp, cfg, settings.get("max_greenfields"))
    return inst


class Infeasible(RuntimeError):
    """The validated rules cannot all be met. Never relaxed automatically: the candidate conflicts are reported."""


def diagnose_infeasibility(data, comp, uc, settings: dict, cfg: dict, max_tests: int = 10) -> dict:
    """Switches off ONE applied constraint at a time and checks whether the model becomes feasible (short solves,
    loose gap: feasibility only). The result explains a conflict; it never changes the register."""
    from backend.model.constraints import Register, compile_constraints

    applied = [c for c in comp.register.constraints if c.is_applied]
    quick = {**(cfg.get("solver") or {}), "mip_gap": 0.2, "time_limit_s": 60, "max_nodes": 200}
    tests = []
    for c in applied[:max_tests]:
        reg = Register([x.model_copy(update={"status": "disabled"}) if x.id == c.id else x
                        for x in comp.register.constraints], comp.register.errors)
        try:
            reg_comp = compile_constraints(data, reg)
            inst = apply_settings(build_instance(data, reg_comp, uc,
                                                 min_new_volume=cfg.get("min_volume_new_product_site", 0.0)),
                                  settings, data, uc, cfg, reg_comp)
            solve(build_model(inst), inst, quick)
            ok = True
        except RuntimeError:
            ok = False
        tests.append(dict(constraint_id=c.id, type=c.type, description=c.description, feasible_without=ok))
    return dict(applied=[c.id for c in applied], tested=len(tests), tests=tests,
                note="Each test switches off one constraint only; the register is unchanged.")


def run(scenario: str | None = None, xlsx: Path | str = DEFAULT_XLSX, register_path: Path | str | None = None,
        allow_not_ready: bool = False, cfg: dict | None = None, out_root: Path | str | None = None,
        model_dir: Path | str | None = None, scenarios_path: Path | str = DEFAULT_SCENARIOS,
        alternatives: int | None = None, run_id: str | None = None, parent: str | None = None,
        settings: dict | None = None) -> dict:
    """Runs one scenario. A name defined in config/scenarios.yaml applies its overrides to the register;
    any other name runs the register as is (or `register_path`).

    Each run gets its own folder `<out_root>/<run_id>` (see library.py): a rerun never overwrites an earlier
    run. `parent` links a rerun to the run it was derived from (e.g. after the consultant changed a constraint).
    `settings` are the run options chosen at launch (see RUN_SETTINGS): objective, closure rules, optimised layers."""
    t0 = time.time()
    cfg = cfg or load_config()
    settings = check_settings(settings or {})
    xlsx = Path(xlsx)
    scenario = scenario or cfg.get("scenario", {}).get("default_name", "base")
    out_root = Path(out_root) if out_root else data_path(cfg.get("scenario", {}).get("output_dir", "data/scenarios"))
    if parent is not None and library.resolve(out_root, parent) is None:
        raise ValueError(f"parent run '{parent}' not found in {out_root}")
    if run_id is not None and not library.valid_id(run_id):
        raise ValueError(f"invalid run id '{run_id}'")
    run_id = run_id or library.new_run_id(out_root, scenario)
    out_dir = out_root / run_id
    model_dir = Path(model_dir) if model_dir else out_dir / "review"
    defs = load_scenarios(scenarios_path)
    base_register = Path(register_path) if register_path else DEFAULT_REGISTER
    register = effective_register(base_register, (defs.get(scenario) or {}).get("overrides", {}),
                                  out_dir / "constraints_snapshot.yaml")

    # 1. gate
    review = model_review(xlsx, out_dir=model_dir, register_path=register)
    if review["ready"]:
        stamp = "VALIDATED DATA (READINESS = YES)"
    else:
        reasons = not_ready_reasons(review, xlsx)
        if not allow_not_ready:
            shutil.rmtree(out_dir, ignore_errors=True)
            raise NotReady(f"The optimisation refuses to run: READINESS = NO ({model_dir / 'model_review.xlsx'}).\n"
                           + "\n".join(reasons)
                           + "\nResolve these points (or, for a demo only, pass --allow-not-ready).")
        stamp = NOT_VALIDATED

    # 2. instance — nothing is filled in silently
    data, comp, uc = review["data"], review["compiled"], review["unit_costs"]
    inst = build_instance(data, comp, uc, min_new_volume=cfg.get("min_volume_new_product_site", 0.0))
    inst = apply_settings(inst, settings, data, uc, cfg, comp)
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
    # the reference cost model has no DC layer: compare without the DC components
    base_comparable = base.objective - sum(base.costs[c] for c in DC_COMPONENTS)
    rel = (base_comparable - ref) / ref if complete and ref else float("nan")
    check = dict(model=base_comparable, reference=ref if complete else float("nan"), rel_diff=rel, tolerance=tol,
                 result=("PASS" if abs(rel) <= tol else "FAIL") if complete else "NOT CHECKABLE")

    # 4. optimisation, then near-optimal alternatives (a different set of open sites, within x % of the best)
    m = build_model(inst, capex_counts=tuple(cfg.get("max_capex_counts", ("closures", "transfers", "options"))))
    card = model_card(m, inst)
    model_hash = write_lp(m, out_dir / "model.lp.gz")        # the exact equations sent to the solver
    try:
        sol = solve(m, inst, cfg.get("solver", {}), zero)
    except RuntimeError as e:
        if "No feasible solution" not in str(e):
            raise
        diag = diagnose_infeasibility(data, comp, uc, settings, cfg)
        (out_dir / "infeasibility.json").write_text(json.dumps(diag, ensure_ascii=False, indent=1, default=str),
                                                    encoding="utf-8")
        culprits = [d for d in diag["tests"] if d["feasible_without"]]
        raise Infeasible(
            f"{e}\nNo constraint is relaxed automatically. Candidate conflicting rules (the model becomes feasible "
            f"when this one alone is switched off): "
            + (", ".join(f"{d['constraint_id']} ({d['description']})" for d in culprits) or "none found one by one — "
               "the conflict involves several rules or the data (capacity, demand)")
            + f"\nDetails: {out_dir / 'infeasibility.json'}") from None
    alt_cfg = cfg.get("alternatives", {}) or {}
    n_alt = int(alt_cfg.get("max", 0) if alternatives is None else alternatives)
    within = float(alt_cfg.get("within", 0.01))
    alts: list[Solution] = []
    last = sol
    for _ in range(n_alt):
        if not exclude_footprint(m, last.o):
            break
        try:
            cand = solve(m, inst, cfg.get("solver", {}), zero)
        except RuntimeError:          # no other feasible footprint
            break
        if cand.objective > sol.objective * (1 + within):
            break
        alts.append(cand)
        last = cand

    # the MIP gap lets an alternative come out slightly cheaper than the first solution: keep the cheapest as best
    ranked = sorted([sol] + alts, key=lambda x: x.objective)
    sol, alts = ranked[0], ranked[1:]

    # 5. outputs
    label = (defs.get(scenario) or {}).get("label", scenario)
    common = dict(scenario=scenario, scenario_label=label, run_id=run_id, parent_run_id=parent, settings=settings,
                  scenario_description=(defs.get(scenario) or {}).get("description", ""),
                  run_at=datetime.now().strftime("%Y-%m-%d %H:%M"), stamp=stamp, data=data, instance=inst,
                  baseline=base, baseline_check=check, solver_cfg=cfg.get("solver", {}), constraints=comp.impact,
                  register_path=register, alternatives_within=within, model_card=card,
                  fingerprints=dict(data=data_fingerprint(data), model=model_hash, solver=solver_version(),
                                    register=hashlib.sha256(register.read_bytes()).hexdigest()))
    alt_table = _alternatives_table(sol, alts)
    shutil.rmtree(out_dir / "alternatives", ignore_errors=True)
    for i, a in enumerate(alts, start=1):
        write_results({**common, "solution": a, "variant": f"alt_{i}", "alternatives": alt_table,
                       "run_seconds": time.time() - t0}, out_dir / "alternatives" / f"alt_{i}")
    ctx = {**common, "solution": sol, "variant": "best", "alternatives": alt_table, "alternative_solutions": alts,
           "run_seconds": time.time() - t0}
    out = write_results(ctx, out_dir)
    ctx["run_seconds"] = time.time() - t0
    fp = common["fingerprints"]
    baseline = library.approved_baseline(sub(out_root.parent, "baselines"), fp["data"])
    library.write_meta(out_dir, dict(
        run_id=run_id, scenario=scenario, label=label, description=common["scenario_description"],
        parent_run_id=parent, created_at=datetime.now().isoformat(timespec="seconds"), stamp=stamp,
        solver_status=sol.status, data_fingerprint=fp["data"], register_fingerprint=fp["register"],
        model_fingerprint=fp["model"], baseline_id=baseline["id"] if baseline else None,
        baseline_name=baseline["name"] if baseline else None, alternatives=len(alts),
        run_seconds=round(ctx["run_seconds"], 1), settings=settings, archived=False))
    return {**ctx, **out, "out_dir": out_dir, "run_id": run_id}


def main(argv=None):
    ap = argparse.ArgumentParser(description="Bottling footprint optimisation (Pyomo + HiGHS)")
    ap.add_argument("--scenario", default=None, help="scenario name: one of config/scenarios.yaml (now, opti, bold) "
                                                     "or any name (register as is); output in "
                                                     "data/scenarios/<name>-<date-time> (never overwritten)")
    ap.add_argument("--all", action="store_true", help="run every scenario of config/scenarios.yaml")
    ap.add_argument("--xlsx", default=str(DEFAULT_XLSX))
    ap.add_argument("--constraints", default=None, help="constraint register to use (default config/constraints.yaml)")
    ap.add_argument("--allow-not-ready", action="store_true",
                    help="demo only: run even if READINESS = NO; results are stamped NOT VALIDATED DATA")
    ap.add_argument("--time-limit", type=float, default=None, help="override solver.time_limit_s")
    ap.add_argument("--mip-gap", type=float, default=None, help="override solver.mip_gap")
    ap.add_argument("--alternatives", type=int, default=None, help="override alternatives.max (0 = best only)")
    ap.add_argument("--parent", default=None, help="run id this run is derived from (rerun after a change)")
    ap.add_argument("--settings", default=None,
                    help='run options as JSON, e.g. \'{"objective": "recurring_only", "optimise_dc": true}\' '
                         f"(keys: {', '.join(RUN_SETTINGS)})")
    args = ap.parse_args(argv)
    cfg = load_config()
    if args.time_limit:
        cfg.setdefault("solver", {})["time_limit_s"] = args.time_limit
    if args.mip_gap:
        cfg.setdefault("solver", {})["mip_gap"] = args.mip_gap
    names = list(load_scenarios()) if args.all else [args.scenario]
    for name in names:
        try:
            res = run(name, args.xlsx, args.constraints, args.allow_not_ready, cfg, alternatives=args.alternatives,
                      parent=args.parent, settings=json.loads(args.settings) if args.settings else None)
        except NotReady as e:
            print(str(e))
            raise SystemExit(2) from None
        except Infeasible as e:
            print(str(e))
            raise SystemExit(3) from None
        _print(res)


def _print(res: dict):
    print(f"Scenario '{res['scenario']}' ({res['scenario_label']}) — run {res['run_id']} — {res['stamp']}")
    print(f"Results: {Path(res['xlsx']).relative_to(ROOT) if Path(res['xlsx']).is_relative_to(ROOT) else res['xlsx']}")
    s = res["tables"]["SUMMARY"]
    for _, r in s[s.item != ""].iterrows():
        v = r["value"]
        if isinstance(v, float):
            v = f"{v:.2%}" if ("%" in r["item"] or "gap" in r["item"].lower()) else \
                f"{v:,.2f}" if abs(v) < 100 else f"{v:,.0f}"
        print(f"  {r['item']:46s} {v}")
    alt = res["alternatives"]
    if len(alt) > 1:
        print("  Near-optimal alternatives:")
        for _, a in alt.iloc[1:].iterrows():
            print(f"    {a['name']}: {a.delta_vs_best_pct:+.2%} — also closes {a.also_closed_vs_best}, "
                  f"keeps open {a.kept_open_vs_best}")
    print()


if __name__ == "__main__":
    main()
