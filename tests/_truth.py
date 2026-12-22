"""Helpers shared by the tests: the clean truth loaded as a Consolidated object."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import pandas as pd

from backend.model.io import Consolidated
from backend.model.schemas import TABLES
from demo_data_generator.messy import generate

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"   # the demo data folder (tests/conftest.py pins FOOTPRINT_DATA_DIR to it)
# Sources to leave out to rebuild the round-1 view (the client's first, deliberately incomplete delivery).
# The P1–P3 tests check how ingestion and quality cope with that messy first delivery.
ROUND1 = ("round2",)


@lru_cache
def truth() -> Consolidated:
    if not (DATA / "_system" / "demo_truth" / "sites.csv").exists():
        generate()
    tables = {}
    for name, spec in TABLES.items():
        df = pd.read_csv(DATA / "_system" / "demo_truth" / f"{name}.csv", keep_default_na=False, na_values=[""])
        for f in spec.fields:
            if f not in df:
                df[f] = pd.NA
        df["source"], df["comment"] = "client_raw", ""
        tables[name] = df
    return Consolidated(tables, {})


def copy_of(data: Consolidated) -> Consolidated:
    return Consolidated({k: v.copy() for k, v in data.tables.items()}, dict(data.controls))
