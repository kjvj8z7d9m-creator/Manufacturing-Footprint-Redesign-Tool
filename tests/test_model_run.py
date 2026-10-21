"""P3 test: the model review is produced and refuses readiness while data or constraints block."""
from __future__ import annotations

import pandas as pd

from backend.ingestion.engine import run as ingest
from backend.ingestion.export import write_consolidated
from backend.model.io import load_consolidated
from backend.model.run import run
from backend.quality.report import run_quality, write_report
from tests._truth import ROUND1


def test_model_review_written_and_not_ready_on_messy_data(tmp_path):
    """Round 1 (first, incomplete client delivery): the model review says NOT READY."""
    xlsx = tmp_path / "consolidated.xlsx"
    write_consolidated(ingest(exclude_deliveries=ROUND1), xlsx)
    write_report(run_quality(load_consolidated(xlsx), decisions_path=None), xlsx, xlsx.with_name("qa_report.json"))
    res = run(xlsx, out_dir=tmp_path / "model")
    assert res["ready"] is False
    sheets = pd.ExcelFile(res["path"]).sheet_names
    assert {"READINESS", "CONSTRAINTS", "CONSTRAINT_CHECKS", "ASSUMPTIONS", "BASELINE_TOTALS", "BASELINE_BY_SITE",
            "ABSORPTION_CURVE", "COST_GAPS"} <= set(sheets)
    a = pd.read_excel(res["path"], sheet_name="ASSUMPTIONS")
    assert {"data completion", "cost model", "parameters"} <= set(a.area)
    assert (tmp_path / "model" / "model_review.json").exists()
