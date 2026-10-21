"""Validation decisions: kept across runs, re-applied to the validation log.

How it works
- You fill `status` / `decision` / `validated_by` / `validation_date` in the VALIDATION_LOG sheet of the
  consolidated Excel (or directly in `config/validation_decisions.csv`).
- Before the Excel is regenerated (ingestion or quality run), `harvest()` copies every decision found
  in the sheet into `config/validation_decisions.csv`, keyed by the stable `item_id`.
- After the validation log is rebuilt, `apply()` writes the stored decisions back onto the matching items.
- A decision whose `item_id` no longer exists (the underlying data changed) is reported as an
  "orphan decision": the new item starts again as `to_validate`. Nothing is validated without your knowledge.
- You can change a decision at any time: edit the sheet or the CSV and re-run.

Validating an item records a human decision; it does not change the data. A blocking item stops
blocking only when the data is fixed (or an explicit rule is added in `config/`).
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_PATH = ROOT / "config" / "validation_decisions.csv"
DECISION_COLUMNS = ["item_id", "status", "decision", "validated_by", "validation_date", "description", "recorded_at"]
OPEN_STATUSES = {"to_validate", "for_information", ""}


def load(path: Path | str = DEFAULT_PATH) -> pd.DataFrame:
    path = Path(path)
    if not path.exists():
        return pd.DataFrame(columns=DECISION_COLUMNS)
    df = pd.read_csv(path, dtype=str, keep_default_na=False)
    for c in DECISION_COLUMNS:
        if c not in df:
            df[c] = ""
    return df[DECISION_COLUMNS]


def save(df: pd.DataFrame, path: Path | str = DEFAULT_PATH) -> None:
    df = df[DECISION_COLUMNS].sort_values("item_id")
    df.to_csv(path, index=False)


def harvest(xlsx_path: Path | str, path: Path | str = DEFAULT_PATH) -> int:
    """Copies the decisions typed in the VALIDATION_LOG sheet into the decisions file. Returns the count."""
    xlsx_path = Path(xlsx_path)
    if not xlsx_path.exists():
        return 0
    try:
        sheet = pd.read_excel(xlsx_path, sheet_name="VALIDATION_LOG", dtype=str, keep_default_na=False)
    except ValueError:  # no VALIDATION_LOG yet
        return 0
    if "item_id" not in sheet:
        return 0
    for c in ("status", "decision", "validated_by", "validation_date", "description"):
        if c not in sheet:
            sheet[c] = ""
    typed = sheet[(~sheet.status.str.strip().isin(OPEN_STATUSES)) | (sheet.decision.str.strip() != "")
                  | (sheet.validated_by.str.strip() != "")]
    if typed.empty:
        return 0
    stored = load(path).set_index("item_id")
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    # a decision recorded after the Excel was last saved (e.g. from the dashboard) is newer: the sheet does not win
    sheet_saved = datetime.fromtimestamp(xlsx_path.stat().st_mtime).strftime("%Y-%m-%d %H:%M")
    n = 0
    for _, r in typed.iterrows():
        if r.item_id in stored.index and str(stored.at[r.item_id, "recorded_at"]) > sheet_saved:
            continue
        new = dict(status=r.status.strip(), decision=r.decision.strip(), validated_by=r.validated_by.strip(),
                   validation_date=r.validation_date.strip(), description=r.description.strip())
        old = stored.loc[r.item_id].to_dict() if r.item_id in stored.index else None
        if old is None or any(old.get(k, "") != v for k, v in new.items() if k != "description"):
            stored.loc[r.item_id, list(new) + ["recorded_at"]] = list(new.values()) + [now]
            n += 1
    save(stored.reset_index().rename(columns={"index": "item_id"}), path)
    return n


def apply(log: pd.DataFrame, path: Path | str = DEFAULT_PATH) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Writes the stored decisions onto the validation log. Returns (log, orphan_decisions)."""
    dec = load(path)
    if dec.empty or log.empty:
        return log, dec.iloc[0:0]
    log = log.copy()
    d = dec.set_index("item_id")
    hit = log.item_id.isin(d.index)
    for c in ("status", "decision", "validated_by", "validation_date"):
        vals = log.loc[hit, "item_id"].map(d[c])
        keep = vals.fillna("").str.strip() != ""
        log.loc[vals[keep].index, c] = vals[keep]
    orphans = dec[~dec.item_id.isin(log.item_id)]
    return log, orphans
