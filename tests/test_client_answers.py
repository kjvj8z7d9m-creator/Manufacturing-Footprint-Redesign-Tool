"""Round 2: the client's answers to the VALIDATION_LOG clear every blocking point, through ingestion."""
from __future__ import annotations

import pandas as pd

from backend.model.run import run as model_review

ANSWERS_FILE = "08_Client_answers_round2.xlsx"


def test_no_blocking_finding_after_round2(round2):
    rep = round2["report"]
    assert rep.status != "blocking", rep.findings[rep.findings.severity == "blocking"].head(10)


def test_model_review_ready_after_round2(round2):
    res = model_review(round2["xlsx"], out_dir=round2["dir"] / "model")
    assert res["ready"] is True
    assert res["baseline"].by_site.complete.all()


def test_most_items_answered_and_only_warnings_left_open(round2):
    man = round2["manifest"]
    s = man["summary"]
    assert s["answered"] + s["derived"] >= 0.9 * s["items"]
    assert 0 < s["unanswered"] <= 0.1 * s["items"]
    assert all(u["severity"] != "blocking" for u in man["unanswered"])


def test_every_answered_value_traced_to_the_answers_file(round2):
    lin = round2["data"].controls["_lineage"]
    lin = lin.assign(key=lin.key.astype(str))
    idx = lin.set_index(["table", "key", "field"]).ref.astype(str)
    missing = []
    for a in round2["manifest"]["answered"]:
        for f in a["answer_fields"]:
            ref = idx.get((a["answer_table"], a["answer_key"], f))
            if ref is None or not str(ref).startswith(ANSWERS_FILE):
                missing.append((a["answer_table"], a["answer_key"], f, ref))
    assert not missing, missing[:10]


def test_products_absent_from_master_now_in_master(round2):
    products = set(round2["data"]["products"].product_id)
    assert set(round2["manifest"]["master_rows"]) <= products
    assert round2["manifest"]["master_rows"]


def test_derived_values_come_from_a_rule_not_from_the_client(round2):
    lin = round2["data"].controls["_lineage"]
    for d in round2["manifest"]["derived"]:
        row = lin[(lin.table == d["table"]) & (lin.key.astype(str) == d["key"]) & (lin.field == d["field"])]
        assert len(row) == 1 and row.source_type.iloc[0] == "assumption", d


def test_values_match_the_truth(round2):
    from tests._truth import truth
    t = truth()
    d = round2["data"]
    p = d["products"].set_index("product_id")
    tp = t["products"].set_index("product_id")
    for pid in round2["manifest"]["master_rows"]:
        assert p.at[pid, "liquid_type"] == tp.at[pid, "liquid_type"]
        assert abs(p.at[pid, "liters_per_bottle"] - tp.at[pid, "liters_per_bottle"]) < 1e-6
    dem = d["demand"].set_index(["product_id", "market_id"]).bottles
    tdem = t["demand"].set_index(["product_id", "market_id"]).bottles
    keys = [tuple(a["answer_key"].split("|")) for a in round2["manifest"]["answered"] if a["answer_table"] == "demand"]
    rel = [(abs(dem[k] - tdem[k]) / tdem[k]) for k in keys]
    assert max(rel) < 0.001
