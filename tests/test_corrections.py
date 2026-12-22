"""Step 6: consultant corrections (rule A21, proposed), project settings, blank template.

Corrections are applied by the ingestion engine as the highest-priority source type `consultant_correction`,
always traced (lineage + VALIDATION_LOG), never creating a row and never guessed when they cannot be applied.
"""
from __future__ import annotations

import pandas as pd
import pytest

from backend.ingestion import corrections as corr
from backend.ingestion import project as proj
from backend.ingestion.engine import run
from backend.ingestion.template import write_blank_template
from backend.model.schemas import SOURCE_TYPES, TABLES
from backend.quality.validation import build_validation_log
from tests._truth import DATA


def _write(path, rows):
    pd.DataFrame(rows, columns=corr.COLUMNS).to_csv(path, index=False)
    return path


@pytest.fixture(scope="module")
def corrected(tmp_path_factory):
    if not (DATA / "01_client_files" / "08_Client_answers_round2.xlsx").exists():
        from demo_data_generator.client_answers import generate
        generate()
    p = _write(tmp_path_factory.mktemp("corr") / "manual_corrections.csv", [
        ["sites", "BTL_001", "fixed_cost_eur", "1000", "Consultant A", "first guess", "2026-12-01T10:00:00"],
        ["sites", "BTL_001", "fixed_cost_eur", "12 345 678", "Consultant A", "Agreed with the plant controller",
         "2026-12-02T10:00:00"],
        ["sites", "BTL_999", "fixed_cost_eur", "1", "Consultant A", "typo", "2026-12-02T10:00:00"],
        ["lines", "BTL_001_L1", "capacity_bottles", "lots", "Consultant A", "bad value", "2026-12-02T10:00:00"],
        ["sites", "BTL_002", "site_id", "BTL_X", "Consultant A", "key", "2026-12-02T10:00:00"],
        ["sites", "BTL_002", "name", "Renamed plant", "", "", "2026-12-02T10:00:00"],
    ])
    return run(corrections_path=p), run(corrections_path=p.with_name("none.csv"))


def test_source_type_declared_in_the_contract():
    assert SOURCE_TYPES[0] == "consultant_correction"


def test_correction_applied_with_lineage_and_latest_wins(corrected):
    res, plain = corrected
    s = res.tables["sites"].set_index("site_id")
    assert s.at["BTL_001", "fixed_cost_eur"] == 12345678
    assert "consultant_correction" in s.at["BTL_001", "source"] or s.at["BTL_001", "source"] == "mixed"
    lin = res.lineage[(res.lineage.table == "sites") & (res.lineage.key == "BTL_001")
                      & (res.lineage.field == "fixed_cost_eur")]
    assert len(lin) == 1                                 # one origin per value
    r = lin.iloc[0]
    assert r.source_type == "consultant_correction" and r.source_id == "manual_corrections.csv:L3"
    before = plain.tables["sites"].set_index("site_id").at["BTL_001", "fixed_cost_eur"]
    assert "Consultant A" in r.ref and "plant controller" in r.ref and "replaces" in r.ref
    assert str(int(before)) in r.ref.replace(".0", "") and "supersedes 1 earlier" in r.ref
    # every other value is untouched
    others = res.tables["sites"].drop(columns=["source"]).set_index("site_id").drop(index="BTL_001")
    pd.testing.assert_frame_equal(others, plain.tables["sites"].drop(columns=["source"]).set_index("site_id")
                                  .drop(index="BTL_001"))


def test_corrections_that_cannot_be_applied_are_reported_never_guessed(corrected):
    res, plain = corrected
    bad = res.issues[res.issues.kind == "correction_not_applied"]
    assert set(bad.source_id) == {"manual_corrections.csv:L4", "manual_corrections.csv:L5",
                                  "manual_corrections.csv:L6", "manual_corrections.csv:L7"}
    assert "BTL_999" not in set(res.tables["sites"].site_id)          # never creates a row
    assert len(res.tables["sites"]) == len(plain.tables["sites"])
    assert res.tables["sites"].set_index("site_id").at["BTL_002", "name"] == \
        plain.tables["sites"].set_index("site_id").at["BTL_002", "name"]


def test_correction_becomes_a_validation_log_item(corrected):
    res, _ = corrected
    log = build_validation_log(pd.DataFrame(columns=["severity", "check_id", "table", "key", "field", "message",
                                                     "value", "action"]), res.lineage, {}, {})
    man = log[log.category == "manual_correction"]
    assert len(man) == 1
    item = man.iloc[0]
    assert (item.status, item.owner, item.severity, item.key, item.field) == \
        ("for_information", "consultant", "info", "BTL_001", "fixed_cost_eur")
    assert "Consultant A" in item.description


def test_append_checks_before_writing(tmp_path):
    p = tmp_path / "c.csv"
    row = corr.append(p, "lines", "BTL_001_L1", "capacity_bottles", "1000000", "Consultant B", "site visit")
    assert row["timestamp"] and corr.load(p).iloc[0].value == "1000000"
    for args in (("nope", "k", "f", "1"), ("lines", "BTL_001_L1", "line_id", "X"),
                 ("lines", "BTL_001_L1", "capacity_bottles", "abc"), ("lines", "BTL_001_L1", "unknown", "1")):
        with pytest.raises(corr.CorrectionError):
            corr.append(p, *args, "Consultant B", "x")
    with pytest.raises(corr.CorrectionError):
        corr.append(p, "lines", "BTL_001_L1", "capacity_bottles", "1", "Consultant B", "  ")
    assert len(corr.load(p)) == 1


def test_project_settings_round_trip_keeps_comments(tmp_path):
    p = tmp_path / "project.yaml"
    p.write_text("# my comment\nexcluded_deliveries: []\n", encoding="utf-8")
    assert proj.excluded_deliveries(p) == []
    proj.save_excluded_deliveries(["round2"], p)
    assert proj.excluded_deliveries(p) == ["round2"] and "# my comment" in p.read_text(encoding="utf-8")
    assert proj.excluded_deliveries(tmp_path / "missing.yaml") == []


def test_ingestion_cli_reads_project_settings_and_flags_override(tmp_path):
    from backend.ingestion import run as cli
    p = tmp_path / "project.yaml"
    proj.save_excluded_deliveries(["round2"], p)
    for args, round2_read in (([], False), (["--include-all-deliveries"], True)):
        out = tmp_path / f"c{len(args)}.xlsx"
        cli.main(["--project", str(p), "--out", str(out), *args])
        ids = set(pd.read_excel(out, sheet_name="_sources").source_id)
        assert ("r2_sites" in ids) is round2_read, args


def test_blank_template_follows_the_contract_and_is_ingestible(tmp_path):
    out = write_blank_template(tmp_path / "blank.xlsx")
    sheets = pd.read_excel(out, sheet_name=None)
    for name, spec in TABLES.items():
        assert list(sheets[name].columns) == spec.columns and sheets[name].empty, name
    f = sheets["_FIELDS"]
    req = f[(f.table == "products") & (f.required == "yes")].field.tolist()
    assert set(req) == set(TABLES["products"].required) | set(TABLES["products"].key)
    assert (f.example.astype(str) != "").sum() > len(f) / 2
