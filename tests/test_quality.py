"""P2 tests: every injected defect that ingestion could not correct must be detected.

Rule: either ingestion recovered the right value (from another source), or quality control
raises a finding on the same table and key. No defect may pass silently.
Every finding and every assumption must also appear in the validation log.
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import pandas as pd

from backend.ingestion.engine import run
from backend.ingestion.export import write_consolidated
from backend.model.io import Consolidated, load_consolidated
from backend.model.schemas import TABLES
from backend.quality.report import run_quality, write_report
from demo_data_generator.messy import generate

ROOT = Path(__file__).resolve().parents[1]
XLSX = ROOT / "data" / "consolidated" / "consolidated.xlsx"


@lru_cache
def ctx():
    manifest = generate()
    write_consolidated(run(), XLSX)
    data = load_consolidated(XLSX)
    rep = run_quality(data)
    write_report(rep, XLSX, XLSX.with_name("qa_report.json"))
    return data, rep, manifest


def _flagged(rep, table: str | None = None) -> set[str]:
    f = rep.findings
    f = f[f.severity.isin(["blocking", "warning"])]
    if table:
        f = f[f.table == table]
    return set(f.key.astype(str)) | set(f.value.astype(str))


def _missing(data, table, key_cols, field) -> set[str]:
    df = data[table]
    return set(df[df[field].isna()][key_cols].astype(str).agg("|".join, axis=1))


def test_status_blocking_while_data_is_missing():
    _, rep, _ = ctx()
    assert rep.status == "blocking"
    assert rep.is_blocking


def test_missing_volumes_detected():
    data, rep, man = ctx()
    flagged = _flagged(rep)
    for pid, mkt in man["sales"]["missing_volume"]:
        assert f"{pid}|{mkt}" in flagged or pid in flagged, (pid, mkt)
    for pid, sid in man["volumes"]["missing_volume"]:
        assert f"{pid}|{sid}" in flagged or pid in flagged, (pid, sid)


def test_products_absent_from_master_detected():
    _, rep, man = ctx()
    r01 = set(rep.findings[rep.findings.check_id == "R01"].key)
    assert set(man["product_master"]["absent_products"]) <= r01


def test_missing_product_attributes_detected():
    data, rep, man = ctx()
    flagged = _flagged(rep, "products")
    still_missing = _missing(data, "products", ["product_id"], "liquid_type")
    assert still_missing and still_missing <= flagged
    assert set(man["product_master"]["blank_liters_per_bottle"]) <= flagged


def test_sites_without_fixed_cost_detected():
    data, rep, man = ctx()
    c03 = set(rep.findings[rep.findings.check_id == "C03"].key)
    s = data["sites"]
    assert set(s[(s.site_type == "bottling") & s.fixed_cost_eur.isna()].site_id) == c03


def test_incomplete_lines_detected():
    data, rep, man = ctx()
    flagged = _flagged(rep, "lines")
    for f in ("liquid_type", "variable_conversion_cost_eur_per_bottle"):
        assert _missing(data, "lines", ["line_id"], f) <= flagged
    assert set(man["template"]["lines_missing_conversion_cost"]) <= flagged


def test_missing_regional_costs_detected():
    data, rep, man = ctx()
    flagged = _flagged(rep)
    have = set(data["transport_rates"][["region", "flow_type"]].astype(str).agg("|".join, axis=1))
    used = set(data["sites"][data["sites"].site_type.isin(["bottling", "dc"])].region)
    for reg in man["logistics"]["missing_rate_regions"]:
        for flow in ("bulk", "finished"):
            key = f"{reg}|{flow}"
            if reg in used and key not in have:
                assert key in flagged, key


def test_conflicts_reported():
    data, rep, _ = ctx()
    s01 = rep.findings[rep.findings.check_id == "S01"]
    assert len(s01) == len(data.controls["_conflicts"]) > 0


def test_unknown_country_reported():
    _, rep, man = ctx()
    assert set(man["sales"]["unknown_countries"]) <= _flagged(rep)


def test_validation_log_covers_findings_and_assumptions():
    data, rep, _ = ctx()
    log = rep.validation_log
    assert log.item_id.is_unique
    to_validate = rep.findings[rep.findings.severity.isin(["blocking", "warning"])]
    assert (log.status == "to_validate").sum() >= len(to_validate)
    assumptions = log[log.category == "assumption"]
    assert {"complexity_coef", "liquid_type"} <= set(assumptions.field)
    lin = data.controls["_lineage"]
    n_assumed = int((lin.source_type == "assumption").sum())
    assert int(assumptions[assumptions.field != "default_bottle_size_used"].rows_affected.sum()) == n_assumed
    assert set(log.owner) <= {"client", "consultant"}
    assert (log.decision == "").all()


def test_validation_log_ids_are_stable():
    data, rep, _ = ctx()
    again = run_quality(data)
    assert list(again.validation_log.item_id) == list(rep.validation_log.item_id)


def test_qa_sheets_written():
    ctx()
    sheets = pd.ExcelFile(XLSX).sheet_names
    assert {"VALIDATION_LOG", "QA_summary", "QA_findings"} <= set(sheets)
    assert XLSX.with_name("qa_report.json").exists()


def test_clean_data_raises_no_blocking_finding():
    """Guard against false positives: on the truth (clean data) no check is blocking."""
    tables = {}
    for name, spec in TABLES.items():
        df = pd.read_csv(ROOT / "data" / "truth" / f"{name}.csv", keep_default_na=False, na_values=[""])
        for f in spec.fields:
            if f not in df:
                df[f] = pd.NA
        df["source"] = "client_raw"
        df["comment"] = ""
        tables[name] = df
    rep = run_quality(Consolidated(tables, {}))
    assert (rep.findings.severity != "blocking").all(), rep.findings[rep.findings.severity == "blocking"].head()
