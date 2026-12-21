"""Client-facing constraints template (workshop) and its import into the constraint register.

The client lists business rules in plain words, one per row:
    Category | Entity / scope | Business constraint | Mandatory? (yes / no) | Comments
Each row is imported as a `custom` constraint with status `proposed`: it is visible in the register and on the
dashboard as "NOT SUPPORTED — backend adaptation required" and is never applied. The consultant then writes the
supported equivalent (form on the Constraints page) or flags that the model needs a new rule family. Nothing is
interpreted automatically (V1: no natural-language interpretation).

    python -m backend.model.constraints_template --template data/templates/constraints_template.xlsx
    python -m backend.model.constraints_template --import filled.xlsx --author "Consultant A"
"""
from __future__ import annotations

import argparse
from pathlib import Path

import pandas as pd
from openpyxl.styles import Font, PatternFill

from backend.api import register
from backend.model.constraints import DEFAULT_PATH

COLUMNS = ["Category", "Entity / scope", "Business constraint", "Mandatory? (yes / no)", "Comments"]
CATEGORIES = ["Site", "Product", "Line", "Logistics", "Financial", "Social / HR", "Regulatory", "Other"]
EXAMPLES = [
    ["Site", "All French sites", "No site closure in France", "yes", "Social agreement until 2028"],
    ["Product", "Brand X Premium", "Must stay bottled in its current country", "yes", "Local brand image"],
    ["Line", "Aged lines", "Max 85 % utilisation", "no", "Peak season buffer"],
]


def write_template(path: Path | str) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with pd.ExcelWriter(path, engine="openpyxl") as xw:
        pd.DataFrame(columns=COLUMNS).to_excel(xw, sheet_name="Constraints", index=False)
        pd.DataFrame(EXAMPLES, columns=COLUMNS).to_excel(xw, sheet_name="Examples", index=False)
        pd.DataFrame({"Category": CATEGORIES}).to_excel(xw, sheet_name="Categories", index=False)
        for ws in xw.sheets.values():
            for c in ws[1]:
                c.font = Font(bold=True, color="FFFFFF")
                c.fill = PatternFill("solid", fgColor="1F3864")
            for col, w in zip("ABCDE", (16, 28, 60, 20, 40), strict=True):
                ws.column_dimensions[col].width = w
    return path


def _yes(v) -> bool | None:
    s = str(v).strip().lower() if pd.notna(v) else ""
    if s in ("yes", "y", "true", "1", "oui", "x"):
        return True
    if s in ("no", "n", "false", "0", "non"):
        return False
    return None


def read_template(path: Path | str) -> list[dict]:
    """Rows of the filled template (sheet 'Constraints'), each as a custom register entry. Empty rows skipped."""
    df = pd.read_excel(path, sheet_name="Constraints", dtype=object)
    missing = [c for c in COLUMNS if c not in df.columns]
    if missing:
        raise ValueError(f"not the constraints template: missing column(s) {missing}")
    out = []
    for _, r in df.iterrows():
        text = str(r["Business constraint"]).strip() if pd.notna(r["Business constraint"]) else ""
        if not text:
            continue
        out.append(dict(type="custom", description=text,
                        category=str(r["Category"]).strip() if pd.notna(r["Category"]) else "",
                        entity=str(r["Entity / scope"]).strip() if pd.notna(r["Entity / scope"]) else "",
                        mandatory=_yes(r["Mandatory? (yes / no)"]),
                        comment=str(r["Comments"]).strip() if pd.notna(r["Comments"]) else "",
                        rationale="Imported from the client constraints template — to translate into a "
                                  "supported rule, or flag as a model extension"))
    return out


def import_template(path: Path | str, register_path: Path | str = DEFAULT_PATH, author: str = "import") -> list[dict]:
    return [register.create(Path(register_path), e, author) for e in read_template(path)]


def main(argv=None):
    ap = argparse.ArgumentParser(description="Client constraints template: write it, or import a filled one")
    ap.add_argument("--template", default=None, help="write an empty template to this path")
    ap.add_argument("--import", dest="imp", default=None, help="import a filled template into the register")
    ap.add_argument("--author", default="import")
    args = ap.parse_args(argv)
    if args.template:
        print(f"Template: {write_template(args.template)}")
    if args.imp:
        added = import_template(args.imp, author=args.author)
        print(f"{len(added)} rule(s) added to config/constraints.yaml as custom / proposed: "
              + ", ".join(a["id"] for a in added))


if __name__ == "__main__":
    main()
