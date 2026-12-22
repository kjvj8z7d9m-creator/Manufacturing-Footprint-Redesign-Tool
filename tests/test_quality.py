"""P2 tests: every injected defect that ingestion could not correct must be detected.

Rule: either ingestion recovered the right value (from another source), or quality control
raises a finding on the same table and key. No defect may pass silently.
Every finding and every assumption must also appear in the validation log.
"""
from __future__ import annotations

import tempfile
from functools import lru_cache
from pathlib import Path

import pandas as pd

from backend.ingestion.engine import run
from backend.ingestion.export import write_consolidated
from backend.model.io import Consolidated, load_consolidated
from backend.model.schemas import TABLES
from backend.quality.report import run_quality, write_report
from demo_data_generator.messy import generate
from tests._truth import DATA, ROUND1

ROOT = Path(__file__).resolve().parents[1]
XLSX = Path(tempfile.mkdtemp(prefix="qa_round1_")) / "consolidated.xlsx"   # never the repo's Excel


@lru_cache
def ctx():
    manifest = generate()
    write_consolidated(run(exclude_deliveries=ROUND1), XLSX)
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


def test_missing_closure_and_line_fixed_costs_detected():
    """C04: costs the optimisation needs (closure of a bottling site, line fixed cost) are flagged when missing."""
    data, rep, man = ctx()
    s = data["sites"]
    assert _missing(data, "lines", ["line_id"], "fixed_cost_eur") <= _flagged(rep, "lines")
    assert set(s.site_id[(s.site_type == "bottling") & s.closure_cost_eur.isna()]) <= _flagged(rep, "sites")
    blank = set(man["capacities"]["blank_fixed_cost"])
    assert blank & _missing(data, "lines", ["line_id"], "fixed_cost_eur")   # the injected defect is not absorbed
    log = rep.validation_log
    assert (log[log.description.str.startswith("[C04]")].category == "missing_data").all()


def test_missing_regional_costs_detected():
    data, rep, man = ctx()
    flagged = _flagged(rep)
    have = set(data["transport_rates"][["region", "flow_type"]].astype(str).agg("|".join, axis=1))
    s = data["sites"]
    # bulk rates are needed where bottling sites are; finished-goods rates where bottling sites or DCs are
    used = {"bulk": set(s[s.site_type == "bottling"].region),
            "finished": set(s[s.site_type.isin(["bottling", "dc"])].region)}
    for reg in man["logistics"]["missing_rate_regions"]:
        for flow in ("bulk", "finished"):
            key = f"{reg}|{flow}"
            if reg in used[flow] and key not in have:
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
        df = pd.read_csv(DATA / "_system" / "demo_truth" / f"{name}.csv", keep_default_na=False, na_values=[""])
        for f in spec.fields:
            if f not in df:
                df[f] = pd.NA
        df["source"] = "client_raw"
        df["comment"] = ""
        tables[name] = df
    rep = run_quality(Consolidated(tables, {}))
    assert (rep.findings.severity != "blocking").all(), rep.findings[rep.findings.severity == "blocking"].head()


def test_assumption_values_not_merged_across_types():
    """1.0 (complexity) and True (is_active) must stay distinct values in the validation log."""
    from backend.quality.validation import build_validation_log
    lin = pd.DataFrame([dict(table="lines", key="L1", field="is_active", value=True, source_type="assumption",
                             source_id="assumptions.yaml:lines.is_active", ref=""),
                        dict(table="products", key="P1", field="complexity_coef", value=1.0, source_type="assumption",
                             source_id="assumptions.yaml:products.complexity_coef", ref="")])
    log = build_validation_log(pd.DataFrame(columns=["check_id", "severity", "table", "key", "field", "message",
                                                     "value", "action"]), lin, {})
    assert set(log.current_value) == {"True", "1.0"}
