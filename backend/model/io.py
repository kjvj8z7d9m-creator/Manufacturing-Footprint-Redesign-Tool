"""Reading the consolidated Excel (used by quality, model, optimisation and the API)."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import pandas as pd

from backend.paths import data_dir, sub

from .schemas import TABLES

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_PATH = sub(data_dir(), "consolidated") / "consolidated.xlsx"
CONTROL_SHEETS = ("_conflicts", "_issues", "_sources", "_lineage")


@dataclass
class Consolidated:
    tables: dict[str, pd.DataFrame]
    controls: dict[str, pd.DataFrame]

    def __getitem__(self, name: str) -> pd.DataFrame:
        return self.tables[name]


def load_consolidated(path: Path | str = DEFAULT_PATH) -> Consolidated:
    sheets = pd.read_excel(path, sheet_name=None, keep_default_na=False, na_values=[""])
    tables = {}
    for name, spec in TABLES.items():
        df = sheets.get(name, pd.DataFrame(columns=spec.columns + ["source", "comment"]))
        for f, dtype in spec.fields.items():
            if f not in df:
                df[f] = pd.NA
            if dtype in ("float", "int"):
                df[f] = pd.to_numeric(df[f], errors="coerce")
            elif dtype == "bool":
                df[f] = df[f].map(lambda v: v if isinstance(v, bool) or pd.isna(v)
                                  else str(v).strip().lower() in ("true", "1")).astype("boolean")
            else:
                df[f] = df[f].astype("string")
        df["comment"] = df.get("comment", pd.Series(dtype="string")).fillna("")
        tables[name] = df
    controls = {k: sheets.get(k, pd.DataFrame()) for k in CONTROL_SHEETS}
    return Consolidated(tables, controls)
