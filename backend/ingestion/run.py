"""Ingestion entry point.

Usage (from the repo root):
    python -m backend.ingestion.run
    python -m backend.ingestion.run --mapping config/mapping.yaml --out data/consolidated/consolidated.xlsx
    python -m backend.ingestion.run --exclude-delivery round2     # round-1 view (before the client's answers)
    python -m backend.ingestion.run --include-all-deliveries      # ignore excluded_deliveries of config/project.yaml

By default the deliveries listed in `excluded_deliveries` of config/project.yaml (set from the dashboard) are left
out; the command-line flags override that list.
"""
from __future__ import annotations

import argparse
from pathlib import Path

import yaml

from backend.paths import data_path, display
from backend.quality import decisions

from . import project
from .engine import ROOT, run
from .export import write_consolidated


def main(argv=None):
    ap = argparse.ArgumentParser(description="Ingestion: client files + template → consolidated Excel")
    ap.add_argument("--mapping", default=str(ROOT / "config" / "mapping.yaml"))
    ap.add_argument("--out", default=None)
    ap.add_argument("--exclude-delivery", action="append", default=[],
                    help="leave out the sources of a delivery tagged in mapping.yaml (e.g. round2 = round-1 view); "
                         "overrides excluded_deliveries of config/project.yaml")
    ap.add_argument("--include-all-deliveries", action="store_true",
                    help="read every delivery, whatever config/project.yaml says")
    ap.add_argument("--project", default=str(ROOT / "config" / "project.yaml"))
    args = ap.parse_args(argv)

    mapping = yaml.safe_load(Path(args.mapping).read_text(encoding="utf-8"))
    out = Path(args.out) if args.out else data_path(mapping["paths"]["output"])
    n = decisions.harvest(out)  # keep the decisions typed in the previous Excel before overwriting it
    if n:
        print(f"{n} validation decision(s) saved to config/validation_decisions.csv")
    if args.include_all_deliveries:
        excluded: list[str] = list(args.exclude_delivery)
    elif args.exclude_delivery:
        excluded = list(args.exclude_delivery)
    else:
        excluded = project.excluded_deliveries(args.project)
    if excluded:
        print(f"Deliveries left out: {', '.join(excluded)}")
    res = run(args.mapping, exclude_deliveries=tuple(excluded))
    write_consolidated(res, out)

    print(f"Consolidated Excel: {display(out)}")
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
