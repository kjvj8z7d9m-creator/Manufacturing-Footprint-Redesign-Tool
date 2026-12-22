"""Quality report: runs the checks, computes the scores, writes the QA sheets and the validation log.

- **Table score** = share of rows with no blocking or warning finding
  (rows expected but absent, e.g. a region without a transport rate, count as findings).
- **Coverage** = share of values coming from the client, the template or an assumption (from `_lineage`).
- **Overall status** = "blocking" if at least one blocking finding remains:
  the optimisation (P4) will refuse to run until it is cleared.
"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path

import pandas as pd
import yaml
from openpyxl import load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

from backend.model.io import Consolidated, load_consolidated
from backend.model.schemas import TABLES
from backend.paths import data_dir, sub

from . import decisions
from .checks import CHECKS, SEVERITIES
from .validation import build_validation_log, summary

ROOT = Path(__file__).resolve().parents[2]
SEV_FILL = {"blocking": "F8CBAD", "warning": "FFE699", "info": "DDEBF7"}
HEADER = dict(font=Font(bold=True, color="FFFFFF"), fill=PatternFill("solid", fgColor="1F3864"))
QA_SHEETS = ("VALIDATION_LOG", "QA_summary", "QA_findings")


@dataclass
class QualityReport:
    status: str
    findings: pd.DataFrame
    by_table: pd.DataFrame
    by_check: pd.DataFrame
    generated_at: str
    validation_log: pd.DataFrame = field(default_factory=pd.DataFrame)
    orphan_decisions: pd.DataFrame = field(default_factory=pd.DataFrame)

    @property
    def is_blocking(self) -> bool:
        return self.status == "blocking"

    def to_json(self) -> dict:
        return {"status": self.status, "generated_at": self.generated_at,
                "by_table": self.by_table.to_dict("records"), "by_check": self.by_check.to_dict("records"),
                "findings": self.findings.to_dict("records"),
                "validation_log": self.validation_log.to_dict("records")}


def load_config(path: Path | str = ROOT / "config" / "quality.yaml") -> dict:
    return yaml.safe_load(Path(path).read_text(encoding="utf-8"))


def run_quality(data: Consolidated, cfg: dict | None = None,
                decisions_path: Path | str | None = decisions.DEFAULT_PATH) -> QualityReport:
    cfg = cfg or load_config()
    rows = []
    for c in CHECKS:
        for f in c.fn(data, cfg):
            rows.append({**asdict(f), "check_title": c.title})
    cols = ["severity", "check_id", "check_title", "family", "table", "key", "field", "message", "value", "action"]
    findings = pd.DataFrame(rows, columns=cols)
    order = {s: i for i, s in enumerate(SEVERITIES)}
    findings = findings.sort_values(["severity", "check_id", "table", "key"],
                                    key=lambda s: s.map(order) if s.name == "severity" else s).reset_index(drop=True)

    lin = data.controls.get("_lineage", pd.DataFrame(columns=["table", "key", "field", "value", "source_type",
                                                              "source_id", "ref"]))
    share = (lin.groupby("table").source_type.value_counts(normalize=True).unstack(fill_value=0)
             if len(lin) else pd.DataFrame())

    def _share(table, stype):
        return round(100 * float(share.loc[table].get(stype, 0)), 1) if table in share.index else 0.0

    by_table = []
    for name, spec in TABLES.items():
        n = len(data[name])
        f = findings[findings.table == name]
        keys_bad = set(f[f.severity.isin(["blocking", "warning"])].key)
        keys_tbl = set(data[name][list(spec.key)].astype(str).agg("|".join, axis=1)) if n else set()
        missing_rows = len(set(f[f.check_id == "C02"].key) - keys_tbl)  # rows expected but absent
        rows_bad = len(keys_bad & keys_tbl) + missing_rows
        n_expected = n + missing_rows
        by_table.append(dict(
            table=name, rows=n,
            blocking=int((f.severity == "blocking").sum()), warning=int((f.severity == "warning").sum()),
            info=int((f.severity == "info").sum()),
            score=round(100 * (1 - rows_bad / n_expected), 1) if n_expected else 0.0,
            pct_values_client=_share(name, "client_raw"), pct_values_template=_share(name, "template"),
            pct_values_assumption=_share(name, "assumption")))
    by_table = pd.DataFrame(by_table)

    by_check = (findings.groupby(["check_id", "check_title", "family", "severity"]).size()
                .rename("count").reset_index())
    status = "blocking" if (findings.severity == "blocking").any() else \
        "warning" if (findings.severity == "warning").any() else "ok"
    vlog = build_validation_log(findings, lin, cfg)
    orphans = pd.DataFrame(columns=decisions.DECISION_COLUMNS)
    if decisions_path is not None:
        vlog, orphans = decisions.apply(vlog, decisions_path)
    return QualityReport(status, findings, by_table, by_check, datetime.now().strftime("%Y-%m-%d %H:%M"), vlog,
                         orphans)


def _write_table(ws, df: pd.DataFrame, start_row: int = 1):
    for j, c in enumerate(df.columns, start=1):
        cell = ws.cell(row=start_row, column=j, value=c)
        cell.font, cell.fill = HEADER["font"], HEADER["fill"]
    for i, row in enumerate(df.itertuples(index=False), start=start_row + 1):
        for j, v in enumerate(row, start=1):
            ws.cell(row=i, column=j, value=None if (isinstance(v, float) and pd.isna(v)) else v)


def write_report(rep: QualityReport, xlsx_path: Path | str, json_path: Path | str | None = None):
    """Adds (or replaces) the VALIDATION_LOG, QA_summary and QA_findings sheets in the consolidated Excel."""
    xlsx_path = Path(xlsx_path)
    wb = load_workbook(xlsx_path)
    for name in QA_SHEETS:
        if name in wb.sheetnames:
            del wb[name]

    # ---------------- VALIDATION_LOG ----------------
    ws = wb.create_sheet("VALIDATION_LOG", 1)
    log = rep.validation_log
    _write_table(ws, log)
    sev_col = list(log.columns).index("severity") + 1
    for i, sev in enumerate(log.severity, start=2):
        ws.cell(row=i, column=sev_col).fill = PatternFill("solid", fgColor=SEV_FILL.get(sev, "FFFFFF"))
    widths = dict(item_id=12, category=20, severity=10, owner=11, status=16, table=18, key=26, field=26,
                  current_value=16, description=70, suggested_action=46, rows_affected=8, affected_keys=40,
                  decision=30, validated_by=16, validation_date=14)
    for j, c in enumerate(log.columns, start=1):
        ws.column_dimensions[get_column_letter(j)].width = widths.get(c, 14)
        if c in ("description", "affected_keys"):
            for i in range(2, len(log) + 2):
                ws.cell(row=i, column=j).alignment = Alignment(wrap_text=False)
    if len(log):
        dv = DataValidation(type="list", formula1='"to_validate,validated,rejected,for_information"',
                            allow_blank=False)
        col = get_column_letter(list(log.columns).index("status") + 1)
        dv.add(f"{col}2:{col}{len(log) + 1}")
        ws.add_data_validation(dv)
    ws.freeze_panes = "B2"
    ws.auto_filter.ref = ws.dimensions

    # ---------------- QA_summary ----------------
    head = [("Overall status", rep.status.upper()), ("Generated on", rep.generated_at),
            ("Rule", "The optimisation cannot run while a blocking finding remains."),
            ("Items to validate", int((log.status == "to_validate").sum()) if len(log) else 0),
            ("Decisions", "Fill status / decision / validated_by / validation_date in VALIDATION_LOG: they are kept "
                          "in config/validation_decisions.csv and re-applied at every run."), ("", "")]
    ws = wb.create_sheet("QA_summary", 2)
    for i, (a, b) in enumerate(head, start=1):
        ws.cell(row=i, column=1, value=a).font = Font(bold=True)
        ws.cell(row=i, column=2, value=b)
    ws.cell(row=1, column=2).fill = PatternFill("solid", fgColor=SEV_FILL.get(rep.status, "C6EFCE"))
    r0 = len(head) + 1
    blocks = (("By table", rep.by_table), ("By check", rep.by_check),
              ("Validation log", summary(log) if len(log) else pd.DataFrame()),
              ("Decisions no longer matching an item (the data changed — re-validate)", rep.orphan_decisions))
    for block_title, df in blocks:
        ws.cell(row=r0, column=1, value=block_title).font = Font(bold=True, size=12)
        _write_table(ws, df, r0 + 1)
        r0 += len(df) + 3
    for j, w in enumerate([24, 46, 14, 10, 10, 10, 18, 20, 22], start=1):
        ws.column_dimensions[get_column_letter(j)].width = w

    # ---------------- QA_findings ----------------
    ws = wb.create_sheet("QA_findings", 3)
    df = rep.findings
    _write_table(ws, df)
    for i, sev in enumerate(df.severity, start=2):
        ws.cell(row=i, column=1).fill = PatternFill("solid", fgColor=SEV_FILL[sev])
    for j, w in enumerate([10, 8, 38, 12, 18, 26, 22, 70, 16, 50], start=1):
        ws.column_dimensions[get_column_letter(j)].width = w
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions
    wb.save(xlsx_path)

    if json_path:
        Path(json_path).write_text(json.dumps(rep.to_json(), ensure_ascii=False, indent=1, default=str),
                                   encoding="utf-8")


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description="Quality control of the consolidated Excel")
    ap.add_argument("--xlsx", default=str(sub(data_dir(), "consolidated") / "consolidated.xlsx"))
    args = ap.parse_args(argv)
    n = decisions.harvest(args.xlsx)
    if n:
        print(f"{n} validation decision(s) saved to config/validation_decisions.csv")
    data = load_consolidated(args.xlsx)
    rep = run_quality(data)
    write_report(rep, args.xlsx, Path(args.xlsx).with_name("qa_report.json"))
    print(f"Quality status: {rep.status.upper()}")
    print(rep.by_table.to_string(index=False))
    print()
    print(rep.by_check.to_string(index=False))
    print()
    print("Validation log:")
    print(summary(rep.validation_log).to_string(index=False))
    return rep
