"""Reproducibility check: runs the same scenario twice (or more) and says whether the results are identical.

Usage (from the repo root):
    python -m backend.optimization.check --scenario bold
    python -m backend.optimization.check --scenario opti --runs 3

Each run writes into a temporary folder (the results of data/scenarios are not touched). For every variant
(best, alt_1, …) the check compares: data / register / model fingerprints, solver status, annual cost, sites
closed and the full production plan (bottles per product and line). Exit code 0 = identical, 1 = different.
"""
from __future__ import annotations

import argparse
import hashlib
import tempfile
from pathlib import Path

from .model import REPRODUCIBLE_STATUSES
from .run import DEFAULT_XLSX, load_config, run


def _plan_hash(sol) -> str:
    x = sol.x.sort_values(["product_id", "line_id"])
    text = "\n".join(f"{p}|{l}|{b:.3f}" for p, l, b in zip(x.product_id, x.line_id, x.bottles))
    return hashlib.sha256(text.encode()).hexdigest()


def _signature(res: dict) -> list[dict]:
    sols = [res["solution"]] + list(res.get("alternative_solutions", []))
    fp = res["fingerprints"]
    return [dict(variant="best" if i == 0 else f"alt_{i}", data=fp["data"], register=fp["register"], model=fp["model"],
                 status=s.status, cost=round(s.objective, 2), closed=", ".join(sorted(s.o.index[s.o == 0])) or "-",
                 plan=_plan_hash(s)) for i, s in enumerate(sols)]


def check(scenario: str, runs: int = 2, xlsx: Path | str = DEFAULT_XLSX, cfg: dict | None = None) -> dict:
    cfg = cfg or load_config()
    sigs, statuses = [], []
    with tempfile.TemporaryDirectory() as tmp:
        for i in range(runs):
            res = run(scenario, xlsx=xlsx, cfg=cfg, out_root=Path(tmp) / f"run{i + 1}", model_dir=Path(tmp) / f"review{i + 1}")
            sigs.append(_signature(res))
            statuses.append([s.status for s in [res["solution"]] + list(res.get("alternative_solutions", []))])
    first = sigs[0]
    diffs = []
    for i, sig in enumerate(sigs[1:], start=2):
        if len(sig) != len(first):
            diffs.append(f"run {i}: {len(sig)} variant(s) vs {len(first)} in run 1")
        for a, b in zip(first, sig):
            for k in ("data", "register", "model", "status", "cost", "closed", "plan"):
                if a[k] != b[k]:
                    diffs.append(f"run {i}, {a['variant']}: {k} differs ({str(a[k])[:40]} vs {str(b[k])[:40]})")
    clocked = sorted({s for run_st in statuses for s in run_st if s == "time_limit"})
    return dict(identical=not diffs, runs=runs, signatures=sigs, differences=diffs,
                stopped_by_clock=bool(clocked),
                all_reproducible=all(s in REPRODUCIBLE_STATUSES for run_st in statuses for s in run_st))


def main(argv=None):
    ap = argparse.ArgumentParser(description="Run a scenario several times and compare the results")
    ap.add_argument("--scenario", default="opti")
    ap.add_argument("--runs", type=int, default=2)
    ap.add_argument("--xlsx", default=str(DEFAULT_XLSX))
    args = ap.parse_args(argv)
    print(f"Running scenario '{args.scenario}' {args.runs} times (results in temporary folders)…")
    out = check(args.scenario, args.runs, args.xlsx)
    for i, sig in enumerate(out["signatures"], start=1):
        for s in sig:
            print(f"  run {i} {s['variant']:6s} status {s['status']:10s} cost {s['cost']:>18,.2f}  "
                  f"model {s['model'][:12]}  plan {s['plan'][:12]}  closed: {s['closed']}")
    if out["identical"]:
        print(f"RESULT: IDENTICAL — {args.runs} runs gave the same model, the same costs, the same sites and the same "
              "production plan, to the bottle.")
        raise SystemExit(0)
    print("RESULT: DIFFERENT")
    for d in out["differences"]:
        print(f"  - {d}")
    if out["stopped_by_clock"]:
        print("  Cause: at least one solve stopped on the time limit (status time_limit). Its result depends on the "
              "machine's speed. Raise solver.time_limit_s, or lower solver.max_nodes, in config/optimisation.yaml.")
    raise SystemExit(1)


if __name__ == "__main__":
    main()
