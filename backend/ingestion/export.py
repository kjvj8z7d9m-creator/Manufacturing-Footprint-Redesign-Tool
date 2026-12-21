"""Writing the consolidated Excel (the P1 deliverable)."""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pandas as pd
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from backend.model.schemas import TABLES

from .engine import IngestionResult

SOURCE_FILL = {"template": "DDEBF7", "assumption": "FCE4D6", "mixed": "FFF2CC", "consultant_correction": "E2EFDA"}
HEADER_FILL = PatternFill("solid", fgColor="1F3864")


def _readme(res: IngestionResult) -> pd.DataFrame:
    rows = [
        ("Consolidated Excel — Maison Arventis Spirits (fictional data)", ""),
        ("Generated on", datetime.now().strftime("%Y-%m-%d %H:%M")),
        ("", ""),
        ("Data sheets", ""),
    ]
    for name, spec in TABLES.items():
        df = res.tables[name]
        rows.append((f"  {name}", f"{len(df)} rows — {spec.description}"))
    rows += [
        ("", ""),
        ("Control sheets", ""),
        ("  VALIDATION_LOG", "Everything to be validated by the consultant or the client (added by the quality step)"),
        ("  QA_summary / QA_findings", "Quality report (added by the quality step)"),
        ("  _conflicts", f"{len(res.conflicts)} contradicting values between sources (the kept value follows the priority client > template > assumption)"),
        ("  _issues", f"{len(res.issues)} issues met during ingestion (unrecognised labels, units, duplicates…)"),
        ("  _sources", "What was read in each file"),
        ("  _lineage", "Origin of every value: file, sheet, row"),
        ("", ""),
        ("Row colours (source column)", ""),
        ("  white", "client_raw: file sent by the client"),
        ("  blue", "template: data-collection template"),
        ("  orange", "assumption: completion assumption (config/assumptions.yaml)"),
        ("  green", "consultant_correction: value corrected by the consultant (config/manual_corrections.csv)"),
        ("  yellow", "mixed: several sources combined on the row"),
        ("", ""),
        ("comment column", "Required fields still missing — handled in quality control (P2)"),
    ]
    return pd.DataFrame(rows, columns=["Item", "Detail"])


def write_consolidated(res: IngestionResult, path: Path | str) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    sheets = {"_README": _readme(res), **res.tables, "_conflicts": res.conflicts, "_issues": res.issues,
              "_sources": res.sources, "_lineage": res.lineage}
    with pd.ExcelWriter(path, engine="openpyxl") as xw:
        for name, df in sheets.items():
            df.to_excel(xw, sheet_name=name, index=False)
            ws = xw.sheets[name]
            ws.freeze_panes = "A2"
            for c in ws[1]:
                c.font = Font(bold=True, color="FFFFFF")
                c.fill = HEADER_FILL
                c.alignment = Alignment(vertical="center")
            for j, col in enumerate(df.columns, start=1):
                sample = df[col].astype(str).head(200)
                width = min(60, max(len(str(col)), *(sample.str.len().tolist() or [0])) + 2)
                ws.column_dimensions[get_column_letter(j)].width = width
            if name in TABLES and "source" in df.columns:
                ncol = len(df.columns)
                for i, src in enumerate(df["source"], start=2):
                    color = SOURCE_FILL.get(src)
                    if color:
                        fill = PatternFill("solid", fgColor=color)
                        for jj in range(1, ncol + 1):
                            ws.cell(row=i, column=jj).fill = fill
            if name in TABLES or name.startswith("_"):
                ws.auto_filter.ref = ws.dimensions
    return path
