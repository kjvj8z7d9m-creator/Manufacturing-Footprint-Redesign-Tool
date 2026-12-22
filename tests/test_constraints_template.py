"""Step 8: client rules the model cannot express stay visible as "not supported" and are never applied."""
from __future__ import annotations

import shutil

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from backend.api.app import create_app
from backend.model.constraints import Constraint, Register, compile_constraints, load_register
from backend.model.constraints_template import COLUMNS, read_template, write_template
from tests._truth import ROOT, truth


def test_custom_rule_is_never_applied_even_if_validated():
    c = Constraint(id="C900", type="custom", description="No night shift in plant X", status="validated", mandatory=True)
    assert not c.is_applied and not c.is_supported
    with pytest.raises(ValueError):
        Constraint(id="C901", type="custom", description="")
    comp = compile_constraints(truth(), Register([c], []))
    row = comp.impact.set_index("constraint_id").loc["C900"]
    assert not row.applied and not row.supported and "NOT SUPPORTED" in row.note and "MANDATORY" in row.note
    assert (comp.findings.constraint_id == "C900").any()


def test_template_roundtrip(tmp_path):
    t = write_template(tmp_path / "t.xlsx")
    assert list(pd.read_excel(t, sheet_name="Constraints").columns) == COLUMNS
    filled = tmp_path / "filled.xlsx"
    with pd.ExcelWriter(filled) as xw:
        pd.DataFrame([["Site", "French sites", "No closure in France", "yes", "social agreement"],
                      [None, None, None, None, None],
                      ["Product", "Brand X", "Stays in Italy", "maybe", ""]], columns=COLUMNS).to_excel(
            xw, sheet_name="Constraints", index=False)
    rows = read_template(filled)
    assert [r["description"] for r in rows] == ["No closure in France", "Stays in Italy"]
    assert rows[0]["mandatory"] is True and rows[1]["mandatory"] is None and rows[0]["type"] == "custom"


def test_import_api_adds_proposed_custom_rules(tmp_path):
    root = tmp_path / "app"
    shutil.copytree(ROOT / "config", root / "config")
    c = TestClient(create_app(root, data_dir=root / "data"))
    assert c.get("/api/constraints/template").content[:2] == b"PK"
    filled = tmp_path / "filled.xlsx"
    with pd.ExcelWriter(filled) as xw:
        pd.DataFrame([["Site", "Plant A", "Keep 2 shifts", "yes", ""]], columns=COLUMNS).to_excel(
            xw, sheet_name="Constraints", index=False)
    r = c.post("/api/constraints/import", files={"file": ("filled.xlsx", filled.read_bytes())})
    assert r.status_code == 201
    new = r.json()["added"][0]
    assert new["type"] == "custom" and new["status"] == "proposed" and new["mandatory"] is True
    reg = load_register(root / "config" / "constraints.yaml")
    assert any(x.id == new["id"] and not x.is_applied for x in reg.constraints)
    lst = {x["id"]: x for x in c.get("/api/constraints").json()["constraints"]}
    assert lst[new["id"]]["supported"] is False
    assert c.post("/api/constraints/import", files={"file": ("x.csv", b"a,b")}).status_code == 422
