"""Consultant corrections: one consolidated value corrected by hand, with provenance (rule A21, proposed).

A consultant corrects a value from the Data page of the dashboard (or by adding a line to the CSV).
Corrections are kept in `config/manual_corrections.csv` (one line per correction, append-only history):

    table, key, field, value, author, reason, timestamp

At each ingestion run the engine applies them as the highest-priority source type `consultant_correction`:
- after the merge of the client / template sources, before the completion assumptions;
- only on an existing row (the key must exist) and a non-key field of the data contract — a correction never
  creates a row;
- the latest line for a (table, key, field) wins; earlier lines stay in the file as history;
- every applied correction replaces the value's `_lineage` entry (source_type `consultant_correction`, with
  author, reason, timestamp and the value it replaced) and becomes a VALIDATION_LOG item
  (category `manual_correction`, status `for_information`, owner consultant);
- a correction that cannot be applied (unknown table / field / key, unreadable value, no author or reason) is
  never guessed: it is reported in `_issues` (`correction_not_applied`).
- a correction whose reason starts with `AI-assisted estimate:` (an estimate proposed by the AI assistant and
  accepted by the consultant, rule A22) is listed in VALIDATION_LOG as an estimate to confirm with the client.
"""
from __future__ import annotations

import csv
from datetime import datetime
from pathlib import Path

import pandas as pd

from backend.model.schemas import TABLES

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_PATH = ROOT / "config" / "manual_corrections.csv"
COLUMNS = ["table", "key", "field", "value", "author", "reason", "timestamp"]
SOURCE_TYPE = "consultant_correction"
# Reason prefix of a correction recorded from an AI-assisted estimate the consultant accepted (rule A22, validated 2026-12-22):
# the quality step lists it as an ESTIMATE to confirm with the client (warning, owner client, to_validate).
ESTIMATE_PREFIX = "AI-assisted estimate:"


def is_estimate(reason_or_ref: str) -> bool:
    return ESTIMATE_PREFIX in str(reason_or_ref or "")


class CorrectionError(ValueError):
    pass


def load(path: Path | str = DEFAULT_PATH) -> pd.DataFrame:
    """All corrections in file order; `line` = line number in the CSV (header = line 1)."""
    path = Path(path)
    if not path.exists():
        return pd.DataFrame(columns=COLUMNS + ["line"])
    df = pd.read_csv(path, dtype=str, keep_default_na=False)
    for c in COLUMNS:
        if c not in df:
            df[c] = ""
    df = df[COLUMNS].copy()
    df["line"] = range(2, len(df) + 2)
    return df


def latest(df: pd.DataFrame) -> pd.DataFrame:
    """The correction in force for each (table, key, field) = the last line of the file, with the number of
    earlier corrections it supersedes."""
    if df.empty:
        return df.assign(superseded=pd.Series(dtype=int))
    n = df.groupby(["table", "key", "field"]).line.transform("size") - 1
    out = df.assign(superseded=n)
    return out.drop_duplicates(["table", "key", "field"], keep="last").reset_index(drop=True)


def check_target(table: str, field: str) -> None:
    if table not in TABLES:
        raise CorrectionError(f"unknown table '{table}'")
    spec = TABLES[table]
    if field not in spec.fields:
        raise CorrectionError(f"unknown field '{field}' in table {table}")
    if field in spec.key:
        raise CorrectionError(f"'{field}' is part of the key of {table}: a key cannot be corrected")


def parse(table: str, field: str, value: str):
    """The value as the engine stores it (same parsing as the template); CorrectionError if unreadable."""
    from .engine import parse_value  # late import: the engine imports this module

    check_target(table, field)
    dtype = TABLES[table].fields[field]
    v = parse_value(value, dtype)
    if v is None:
        raise CorrectionError(f"value '{value}' is empty or not a valid {dtype} for {table}.{field}")
    return v


def append(path: Path | str, table: str, key: str, field: str, value: str, author: str, reason: str,
           timestamp: str | None = None) -> dict:
    """Checks then appends one correction (never rewrites the earlier lines)."""
    author, reason, value = author.strip(), reason.strip(), str(value).strip()
    if not author:
        raise CorrectionError("author is required")
    if not reason:
        raise CorrectionError("reason is required")
    parse(table, field, value)
    row = dict(table=table, key=key, field=field, value=value, author=author, reason=reason,
               timestamp=timestamp or datetime.now().isoformat(timespec="seconds"))
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    new = not path.exists() or path.stat().st_size == 0
    with path.open("a", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=COLUMNS)
        if new:
            w.writeheader()
        w.writerow(row)
    return row
