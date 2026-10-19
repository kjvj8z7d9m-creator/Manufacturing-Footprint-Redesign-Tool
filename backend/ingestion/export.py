"""Écriture de l'Excel consolidé (le livrable de la P1)."""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pandas as pd
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from backend.model.schemas import TABLES

from .engine import IngestionResult

SOURCE_FILL = {"template": "DDEBF7", "assumption": "FCE4D6", "mixed": "FFF2CC"}
HEADER_FILL = PatternFill("solid", fgColor="1F3864")


def _readme(res: IngestionResult) -> pd.DataFrame:
    rows = [
        ("Excel consolidé — Maison Arventis Spirits (données fictives)", ""),
        ("Généré le", datetime.now().strftime("%Y-%m-%d %H:%M")),
        ("", ""),
        ("Onglets de données", ""),
    ]
    for name, spec in TABLES.items():
        df = res.tables[name]
        rows.append((f"  {name}", f"{len(df)} lignes — {spec.description}"))
    rows += [
        ("", ""),
        ("Onglets de contrôle", ""),
        ("  _conflicts", f"{len(res.conflicts)} valeurs contradictoires entre sources (la valeur retenue suit la priorité client > template > hypothèse)"),
        ("  _issues", f"{len(res.issues)} anomalies rencontrées pendant l'ingestion (libellés non reconnus, unités, doublons…)"),
        ("  _sources", "Ce qui a été lu dans chaque fichier"),
        ("  _lineage", "Origine de chaque valeur : fichier, onglet, ligne"),
        ("", ""),
        ("Lecture des couleurs (colonne source)", ""),
        ("  blanc", "client_raw : fichier envoyé par le client"),
        ("  bleu", "template : template de collecte"),
        ("  orange", "assumption : hypothèse de complétion (config/assumptions.yaml)"),
        ("  jaune", "mixed : plusieurs sources combinées sur la ligne"),
        ("", ""),
        ("Colonne comment", "Champs indispensables encore manquants — à traiter en phase de contrôle qualité (P2)"),
    ]
    return pd.DataFrame(rows, columns=["Élément", "Détail"])


def write_consolidated(res: IngestionResult, path: Path | str) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    sheets = {"_LISEZMOI": _readme(res), **res.tables, "_conflicts": res.conflicts, "_issues": res.issues,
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
                j = list(df.columns).index("source") + 1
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
