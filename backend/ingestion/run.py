"""Ingestion entry point.

Usage (from the repo root):
    python -m backend.ingestion.run
    python -m backend.ingestion.run --mapping config/mapping.yaml --out data/consolidated/consolidated.xlsx
"""
from __future__ import annotations

import argparse
from pathlib import Path

import yaml

from .engine import ROOT, run
from backend.quality import decisions

from .export import write_consolidated


def main(argv=None):
    ap = argparse.ArgumentParser(description="Ingestion: client files + template → consolidated Excel")
    ap.add_argument("--mapping", default=str(ROOT / "config" / "mapping.yaml"))
    ap.add_argument("--out", default=None)
    args = ap.parse_args(argv)

    mapping = yaml.safe_load(Path(args.mapping).read_text(encoding="utf-8"))
    out = Path(args.out) if args.out else ROOT / mapping["paths"]["output"]
    n = decisions.harvest(out)  # keep the decisions typed in the previous Excel before overwriting it
    if n:
        print(f"{n} validation decision(s) saved to config/validation_decisions.csv")
    res = run(args.mapping)
    write_consolidated(res, out)

    print(f"Consolidated Excel: {out.relative_to(ROOT) if out.is_relative_to(ROOT) else out}")
    for name, df in res.tables.items():
        incomplete = (df["comment"] != "").sum()
        print(f"  {name:22s} {len(df):6d} rows" + (f"   ({incomplete} incomplete)" if incomplete else ""))
    print(f"  conflicts between sources : {len(res.conflicts)}")
    print(f"  ingestion issues          : {len(res.issues)}")
    if len(res.issues):
        print(res.issues.kind.value_counts().to_string())
    print("Next step: python -m backend.quality.run")


if __name__ == "__main__":
    main()
