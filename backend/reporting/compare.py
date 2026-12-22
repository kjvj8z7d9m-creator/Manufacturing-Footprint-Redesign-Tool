"""Multi-scenario comparison workbook: several runs of the scenario library side by side.

    python -m backend.reporting.compare                       # newest run of every scenario
    python -m backend.reporting.compare opti-20261222-010000 bold-20261222-011500

Sheets
    INDEX        one row per run: id, scenario, label, parent, created, data readiness, solver status, stale flag
    SUMMARY      every SUMMARY item (rows) × run (columns)
    SAVINGS      cost by lever: baseline, then each run's cost and savings
    SITES        each bottling site: volume before, then status and volume after in each run
Every value comes from the runs' results.json (no recomputation), so the workbook reconciles with the dashboard
and with each run's own results.xlsx.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import pandas as pd

from backend.optimization import library
from backend.optimization.results import _write
from backend.paths import data_dir, sub

ROOT = Path(__file__).resolve().parents[2]
SCEN_DIR = sub(data_dir(), "scenarios")
OUT_DIR = sub(data_dir(), "reports")


def _load(root: Path, run_ids: list[str]) -> list[tuple[dict, dict]]:
    runs = []
    for rid in run_ids:
        d = library.resolve(root, rid)
        if d is None:
            raise KeyError(f"run '{rid}' not found")
        meta = library.read_meta(d) or {}
        res = json.loads((d / "results.json").read_text(encoding="utf-8"))
        runs.append((meta, res))
    if not runs:
        raise ValueError("no run to compare")
    return runs


def comparison_tables(root: Path, run_ids: list[str], current_fingerprint: str | None = None) -> dict[str, pd.DataFrame]:
    runs = _load(Path(root), run_ids)
    cols = [m["run_id"] for m, _ in runs]

    index = pd.DataFrame([dict(
        run_id=m["run_id"], scenario=m.get("scenario"), label=m.get("label"), parent_run_id=m.get("parent_run_id"),
        created_at=m.get("created_at"), data_readiness=m.get("stamp"), solver_status=m.get("solver_status"),
        baseline=m.get("baseline_name") or m.get("baseline_id"),
        stale=(None if current_fingerprint is None or not m.get("data_fingerprint")
               else m.get("data_fingerprint") != current_fingerprint),
        archived=m.get("archived", False)) for m, _ in runs])

    items: list[str] = []
    for _, r in runs:
        for row in r.get("summary", []):
            if row.get("item") and row["item"] not in items:
                items.append(row["item"])
    summary = pd.DataFrame({"item": items})
    for col, (_, r) in zip(cols, runs, strict=True):
        vals = {row["item"]: row.get("value") for row in r.get("summary", []) if row.get("item")}
        summary[col] = [vals.get(i) for i in items]

    levers: list[tuple[str, str]] = []
    for _, r in runs:
        for row in r.get("savings_by_lever", []):
            if (row["lever"], row["label"]) not in levers:
                levers.append((row["lever"], row["label"]))
    savings = pd.DataFrame(levers, columns=["lever", "label"])
    first = {row["lever"]: row for row in runs[0][1].get("savings_by_lever", [])}
    savings["baseline_eur"] = [first.get(lv, {}).get("baseline_eur") for lv, _ in levers]
    for col, (_, r) in zip(cols, runs, strict=True):
        by = {row["lever"]: row for row in r.get("savings_by_lever", [])}
        savings[f"{col} cost_eur"] = [by.get(lv, {}).get("scenario_eur") for lv, _ in levers]
        savings[f"{col} savings_eur"] = [by.get(lv, {}).get("savings_eur") for lv, _ in levers]

    site_ids: list[str] = []
    names: dict[str, str] = {}
    before: dict[str, float] = {}
    for _, r in runs:
        for s in r.get("sites", []):
            if s["site_id"] not in names:
                site_ids.append(s["site_id"])
                names[s["site_id"]] = s.get("name", "")
                before[s["site_id"]] = s.get("volume_before")
    sites = pd.DataFrame(dict(site_id=site_ids, name=[names[s] for s in site_ids],
                              volume_before=[before[s] for s in site_ids]))
    for col, (_, r) in zip(cols, runs, strict=True):
        by = {s["site_id"]: s for s in r.get("sites", [])}
        sites[f"{col} status"] = [by.get(s, {}).get("status") for s in site_ids]
        sites[f"{col} volume_after"] = [by.get(s, {}).get("volume_after") for s in site_ids]
    return {"INDEX": index, "SUMMARY": summary, "SAVINGS": savings, "SITES": sites}


def write_comparison(path: Path, tables: dict[str, pd.DataFrame]) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with pd.ExcelWriter(path, engine="openpyxl") as xw:
        for name, df in tables.items():
            _write(xw, name, df)
    return path


def main(argv=None):
    ap = argparse.ArgumentParser(description="Side-by-side comparison workbook of several optimisation runs")
    ap.add_argument("runs", nargs="*", help="run ids (default: newest run of every scenario)")
    ap.add_argument("--out", default=None)
    args = ap.parse_args(argv)
    ids = args.runs or [m["run_id"] for m in library.latest_runs(SCEN_DIR).values()]
    out = Path(args.out) if args.out else OUT_DIR / "scenario_comparison.xlsx"
    print(f"Comparison of {len(ids)} run(s): {write_comparison(out, comparison_tables(SCEN_DIR, ids))}")


if __name__ == "__main__":
    main()
