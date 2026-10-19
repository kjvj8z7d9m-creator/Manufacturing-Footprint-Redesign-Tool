"""Rapport qualité : exécute les contrôles, calcule les scores, écrit l'onglet QA.

Le **score d'une table** = part des lignes sans anomalie bloquante ni alerte
(les lignes attendues mais absentes, ex. une région sans taux de transport, comptent comme anomalies).
La **couverture** = part des valeurs venant du client, du template ou d'une hypothèse (d'après `_lineage`).
Le **statut global** = « bloquant » s'il reste au moins une anomalie bloquante :
l'optimisation (P4) refusera de tourner tant que ce statut n'est pas levé.
"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path

import pandas as pd
import yaml
from openpyxl import load_workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

from backend.model.io import Consolidated, load_consolidated
from backend.model.schemas import TABLES

from .checks import CHECKS, SEVERITIES

ROOT = Path(__file__).resolve().parents[2]
SEV_FILL = {"bloquant": "F8CBAD", "alerte": "FFE699", "info": "DDEBF7"}


@dataclass
class QualityReport:
    status: str
    findings: pd.DataFrame
    by_table: pd.DataFrame
    by_check: pd.DataFrame
    generated_at: str

    @property
    def is_blocking(self) -> bool:
        return self.status == "bloquant"

    def to_json(self) -> dict:
        return {"status": self.status, "generated_at": self.generated_at,
                "by_table": self.by_table.to_dict("records"), "by_check": self.by_check.to_dict("records"),
                "findings": self.findings.to_dict("records")}


def load_config(path: Path | str = ROOT / "config" / "quality.yaml") -> dict:
    return yaml.safe_load(Path(path).read_text(encoding="utf-8"))


def run_quality(data: Consolidated, cfg: dict | None = None) -> QualityReport:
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

    lin = data.controls.get("_lineage", pd.DataFrame(columns=["table", "source_type"]))
    share = (lin.groupby("table").source_type.value_counts(normalize=True).unstack(fill_value=0)
             if len(lin) else pd.DataFrame())

    def _share(table, stype):
        return round(100 * float(share.loc[table].get(stype, 0)), 1) if table in share.index else 0.0

    by_table = []
    for name, spec in TABLES.items():
        n = len(data[name])
        f = findings[findings.table == name]
        keys_bad = set(f[f.severity.isin(["bloquant", "alerte"])].key)
        keys_tbl = set(data[name][list(spec.key)].astype(str).agg("|".join, axis=1)) if n else set()
        missing_rows = len(set(f[f.check_id == "C02"].key) - keys_tbl)  # lignes attendues mais absentes
        rows_bad = len(keys_bad & keys_tbl) + missing_rows
        n_expected = n + missing_rows
        by_table.append(dict(
            table=name, lignes=n,
            bloquant=int((f.severity == "bloquant").sum()), alerte=int((f.severity == "alerte").sum()),
            info=int((f.severity == "info").sum()),
            score=round(100 * (1 - rows_bad / n_expected), 1) if n_expected else 0.0,
            pct_valeurs_client=_share(name, "client_raw"), pct_valeurs_template=_share(name, "template"),
            pct_valeurs_hypothese=_share(name, "assumption")))
    by_table = pd.DataFrame(by_table)

    by_check = (findings.groupby(["check_id", "check_title", "family", "severity"]).size()
                .rename("nombre").reset_index())
    status = "bloquant" if (findings.severity == "bloquant").any() else \
        "alerte" if (findings.severity == "alerte").any() else "ok"
    return QualityReport(status, findings, by_table, by_check, datetime.now().strftime("%Y-%m-%d %H:%M"))


def write_report(rep: QualityReport, xlsx_path: Path | str, json_path: Path | str | None = None):
    """Ajoute (ou remplace) les onglets QA_synthese et QA_anomalies dans l'Excel consolidé."""
    xlsx_path = Path(xlsx_path)
    wb = load_workbook(xlsx_path)
    for name in ("QA_synthese", "QA_anomalies"):
        if name in wb.sheetnames:
            del wb[name]

    head = [("Statut global", rep.status.upper()), ("Généré le", rep.generated_at),
            ("Règle", "L'optimisation ne peut pas tourner tant qu'il reste une anomalie bloquante."), ("", "")]
    ws = wb.create_sheet("QA_synthese", 1)
    for i, (a, b) in enumerate(head, start=1):
        ws.cell(row=i, column=1, value=a).font = Font(bold=True)
        ws.cell(row=i, column=2, value=b)
    ws.cell(row=1, column=2).fill = PatternFill("solid", fgColor=SEV_FILL.get(rep.status, "C6EFCE"))
    r0 = len(head) + 1
    for block_title, df in (("Par table", rep.by_table), ("Par contrôle", rep.by_check)):
        ws.cell(row=r0, column=1, value=block_title).font = Font(bold=True, size=12)
        for j, c in enumerate(df.columns, start=1):
            cell = ws.cell(row=r0 + 1, column=j, value=c)
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = PatternFill("solid", fgColor="1F3864")
        for i, row in enumerate(df.itertuples(index=False), start=r0 + 2):
            for j, v in enumerate(row, start=1):
                ws.cell(row=i, column=j, value=v)
        r0 += len(df) + 3
    for j, w in enumerate([24, 46, 14, 10, 10, 10, 18, 20, 20], start=1):
        ws.column_dimensions[get_column_letter(j)].width = w

    ws = wb.create_sheet("QA_anomalies", 2)
    df = rep.findings
    for j, c in enumerate(df.columns, start=1):
        cell = ws.cell(row=1, column=j, value=c)
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="1F3864")
    for i, row in enumerate(df.itertuples(index=False), start=2):
        for j, v in enumerate(row, start=1):
            ws.cell(row=i, column=j, value=v)
        ws.cell(row=i, column=1).fill = PatternFill("solid", fgColor=SEV_FILL[row.severity])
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
    ap = argparse.ArgumentParser(description="Contrôle qualité de l'Excel consolidé")
    ap.add_argument("--xlsx", default=str(ROOT / "data" / "consolidated" / "consolidated.xlsx"))
    args = ap.parse_args(argv)
    data = load_consolidated(args.xlsx)
    rep = run_quality(data)
    write_report(rep, args.xlsx, Path(args.xlsx).with_name("qa_report.json"))
    print(f"Statut qualité : {rep.status.upper()}")
    print(rep.by_table.to_string(index=False))
    print()
    print(rep.by_check.to_string(index=False))
    return rep
