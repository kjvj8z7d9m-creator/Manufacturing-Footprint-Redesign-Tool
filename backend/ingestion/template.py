"""Blank data-collection template, derived from the data contract (`backend.model.schemas.TABLES`).

One sheet per table, the columns are the contract's fields (so a filled template is read by the `columns:
identity` sources of config/mapping.yaml without any mapping work). Required fields and key fields are
highlighted in the header and carry a cell note. The `_FIELDS` sheet lists every field with its type, whether it
is a key / required, and an example value; the example row is kept there, never in the data sheets, so an
untouched template never feeds a value into the consolidated data.

Usage:  python -m backend.ingestion.template [--out data/templates/Data_collection_template_blank.xlsx]
"""
from __future__ import annotations

import argparse
from pathlib import Path

import pandas as pd
import yaml
from openpyxl.comments import Comment
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

from backend.model.schemas import TABLES
from backend.paths import data_dir, sub

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_OUT = sub(data_dir(), "templates") / "Data_collection_template_blank.xlsx"
EXAMPLES = ROOT / "config" / "reference" / "template_examples.yaml"
HEADER = PatternFill("solid", fgColor="1F3864")
KEY = PatternFill("solid", fgColor="7F6000")
REQUIRED = PatternFill("solid", fgColor="B5762A")


def _examples(path: Path) -> dict:
    return (yaml.safe_load(path.read_text(encoding="utf-8")) or {}) if path.exists() else {}


def fields_table(examples: dict | None = None) -> pd.DataFrame:
    ex = _examples(EXAMPLES) if examples is None else examples
    rows = []
    for name, spec in TABLES.items():
        for f in spec.columns:
            rows.append(dict(table=name, field=f, type=spec.fields[f], key="yes" if f in spec.key else "",
                             required="yes" if f in spec.required or f in spec.key else "",
                             example=(ex.get(name) or {}).get(f, ""), table_description=spec.description))
    return pd.DataFrame(rows)


def write_blank_template(out: Path | str = DEFAULT_OUT, examples: dict | None = None) -> Path:
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    readme = pd.DataFrame({"Instructions": [
        "Data-collection template (blank) — generated from the data contract (backend/model/schemas.py)",
        "One sheet per table; do not rename the sheets or the column headers.",
        "Dark gold header = key field (must be unique on each row); copper header = required by the optimisation.",
        "Units: bottles, litres, euros, km. Leave blank when unknown: never enter 0 for missing data.",
        "Identifiers: BTL_xxx (bottling), DST_xxx (distillery), DC_xxx, PRD_xxxx, MKT_<ISO2>.",
        "The _FIELDS sheet lists every column with its type and an example value.",
    ]})
    fields = fields_table(examples)
    with pd.ExcelWriter(out, engine="openpyxl") as xw:
        readme.to_excel(xw, sheet_name="_README", index=False)
        xw.sheets["_README"].column_dimensions["A"].width = 110
        for name, spec in TABLES.items():
            pd.DataFrame(columns=spec.columns).to_excel(xw, sheet_name=name, index=False)
            ws = xw.sheets[name]
            for j, f in enumerate(spec.columns, start=1):
                c = ws.cell(row=1, column=j)
                c.font = Font(bold=True, color="FFFFFF")
                c.fill = KEY if f in spec.key else REQUIRED if f in spec.required else HEADER
                kind = "key" if f in spec.key else "required" if f in spec.required else "optional"
                c.comment = Comment(f"{kind} — type {spec.fields[f]}", "template")
                ws.column_dimensions[get_column_letter(j)].width = max(14, len(f) + 4)
            ws.freeze_panes = "A2"
        fields.to_excel(xw, sheet_name="_FIELDS", index=False)
        ws = xw.sheets["_FIELDS"]
        for c in ws[1]:
            c.font = Font(bold=True, color="FFFFFF")
            c.fill = HEADER
        for col, w in zip("ABCDEFG", (20, 40, 8, 6, 9, 22, 90)):
            ws.column_dimensions[col].width = w
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description="Blank data-collection template from the data contract")
    ap.add_argument("--out", default=str(DEFAULT_OUT))
    args = ap.parse_args(argv)
    print(f"Blank template: {write_blank_template(args.out)}")


if __name__ == "__main__":
    main()
