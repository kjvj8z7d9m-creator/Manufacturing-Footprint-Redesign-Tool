"""Tests: validation decisions survive a regeneration of the Excel and are re-applied."""
from __future__ import annotations

import pandas as pd
from openpyxl import load_workbook

from backend.ingestion.engine import run
from backend.ingestion.export import write_consolidated
from backend.model.io import load_consolidated
from backend.quality import decisions
from backend.quality.report import run_quality, write_report
from tests._truth import ROUND1


def test_decisions_are_harvested_and_reapplied(tmp_path):
    # temporary folder: a run interrupted mid-test can never leave stale files behind
    tmp_xlsx = tmp_path / "consolidated.xlsx"
    tmp_dec = tmp_path / "decisions.csv"
    try:
        write_consolidated(run(exclude_deliveries=ROUND1), tmp_xlsx)
        rep = run_quality(load_consolidated(tmp_xlsx), decisions_path=tmp_dec)
        write_report(rep, tmp_xlsx)
        # a human types two decisions in the VALIDATION_LOG sheet
        wb = load_workbook(tmp_xlsx)
        ws = wb["VALIDATION_LOG"]
        cols = {c.value: c.column for c in ws[1]}
        ids = [ws.cell(row=r, column=cols["item_id"]).value for r in (2, 3)]
        ws.cell(row=2, column=cols["status"], value="validated")
        ws.cell(row=2, column=cols["decision"], value="OK, confirmed with the plant manager")
        ws.cell(row=3, column=cols["status"], value="rejected")
        ws.cell(row=3, column=cols["validated_by"], value="Consultant A")
        wb.save(tmp_xlsx)

        assert decisions.harvest(tmp_xlsx, tmp_dec) == 2
        # the Excel is regenerated from scratch: decisions come back from the decisions file
        write_consolidated(run(exclude_deliveries=ROUND1), tmp_xlsx)
        rep2 = run_quality(load_consolidated(tmp_xlsx), decisions_path=tmp_dec)
        log = rep2.validation_log.set_index("item_id")
        assert log.loc[ids[0], "status"] == "validated"
        assert log.loc[ids[0], "decision"] == "OK, confirmed with the plant manager"
        assert log.loc[ids[1], "status"] == "rejected" and log.loc[ids[1], "validated_by"] == "Consultant A"
        assert rep2.orphan_decisions.empty
        # a decision can be changed later
        d = decisions.load(tmp_dec)
        d.loc[d.item_id == ids[1], "status"] = "validated"
        decisions.save(d, tmp_dec)
        rep3 = run_quality(load_consolidated(tmp_xlsx), decisions_path=tmp_dec)
        assert rep3.validation_log.set_index("item_id").loc[ids[1], "status"] == "validated"
    finally:
        for p in (tmp_xlsx, tmp_dec):
            if p.exists():
                p.unlink()


def test_orphan_decisions_are_reported(tmp_path):
    tmp_dec = tmp_path / "decisions2.csv"
    try:
        row = {"item_id": "V-deadbeef", "status": "validated", "decision": "", "validated_by": "",
               "validation_date": "", "description": "an item whose data has since changed", "recorded_at": ""}
        decisions.save(pd.DataFrame([row], columns=decisions.DECISION_COLUMNS), tmp_dec)
        rep = run_quality(load_consolidated(), decisions_path=tmp_dec)
        assert list(rep.orphan_decisions.item_id) == ["V-deadbeef"]
    finally:
        if tmp_dec.exists():
            tmp_dec.unlink()


def test_dashboard_decision_not_overwritten_by_an_older_excel(tmp_path):
    """A decision saved after the Excel was written (dashboard) survives the next harvest of that Excel."""
    import os
    xlsx = tmp_path / "c.xlsx"
    dec_path = tmp_path / "d.csv"
    pd.DataFrame([dict(item_id="V-1", status="rejected", decision="old", validated_by="", validation_date="",
                       description="x")]).to_excel(xlsx, sheet_name="VALIDATION_LOG", index=False)
    os.utime(xlsx, (0, 0))   # the Excel is old
    decisions.save(pd.DataFrame([dict(item_id="V-1", status="validated", decision="new", validated_by="Consultant A",
                                      validation_date="", description="x", recorded_at="2026-10-21 10:00")]), dec_path)
    assert decisions.harvest(xlsx, dec_path) == 0
    assert decisions.load(dec_path).set_index("item_id").at["V-1", "status"] == "validated"
