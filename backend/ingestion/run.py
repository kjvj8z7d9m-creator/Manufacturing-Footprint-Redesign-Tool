"""Point d'entrée de l'ingestion.

Usage (depuis la racine du repo) :
    python -m backend.ingestion.run
    python -m backend.ingestion.run --mapping config/mapping.yaml --out data/consolidated/consolidated.xlsx
"""
from __future__ import annotations

import argparse
from pathlib import Path

import yaml

from .engine import ROOT, run
from .export import write_consolidated


def main(argv=None):
    ap = argparse.ArgumentParser(description="Ingestion : fichiers client + template → Excel consolidé")
    ap.add_argument("--mapping", default=str(ROOT / "config" / "mapping.yaml"))
    ap.add_argument("--out", default=None)
    args = ap.parse_args(argv)

    mapping = yaml.safe_load(Path(args.mapping).read_text(encoding="utf-8"))
    out = Path(args.out) if args.out else ROOT / mapping["paths"]["output"]
    res = run(args.mapping)
    write_consolidated(res, out)

    print(f"Excel consolidé : {out.relative_to(ROOT) if out.is_relative_to(ROOT) else out}")
    for name, df in res.tables.items():
        incomplete = (df["comment"] != "").sum()
        print(f"  {name:22s} {len(df):6d} lignes" + (f"   ({incomplete} incomplètes)" if incomplete else ""))
    print(f"  conflits entre sources : {len(res.conflicts)}")
    print(f"  anomalies d'ingestion  : {len(res.issues)}")
    if len(res.issues):
        print(res.issues.kind.value_counts().to_string())


if __name__ == "__main__":
    main()
