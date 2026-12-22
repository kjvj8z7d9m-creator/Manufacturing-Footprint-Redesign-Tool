"""Validation log: one list of everything a human must confirm before the data is trusted.

It gathers, in a single sheet (VALIDATION_LOG):
- missing data          (required fields, missing cost rows, products absent from the master…)
- assumptions applied   (one row per assumption rule and value, with the list of rows affected)
- conflicts             (template vs client values)
- unrecognised labels   (site / country / product / vocabulary not recognised during ingestion)
- data anomalies        (inconsistencies, unusual values)
- automatic corrections (for information: negative signs flipped, duplicates removed…)
- manual corrections    (for information: values corrected by the consultant, rule A21 — who, why, what it replaced;
                         an AI-assisted estimate, rule A22, is a warning to confirm with the client)

Each item has an owner (client or consultant), a status and empty decision columns to fill in.
`item_id` is stable across runs (hash of the item's content), so decisions can later be
stored and re-applied automatically (planned with the dashboard, P5).
"""
from __future__ import annotations

import hashlib
from pathlib import Path

import pandas as pd
import yaml

from backend.ingestion.corrections import is_estimate

ROOT = Path(__file__).resolve().parents[2]

COLUMNS = ["item_id", "category", "severity", "owner", "status", "table", "key", "field", "current_value",
           "description", "suggested_action", "rows_affected", "affected_keys", "decision", "validated_by",
           "validation_date"]

LABEL_KINDS = {"site_unresolved", "country_unresolved", "product_unresolved", "value_unrecognised", "unit_unknown"}


def _category(row: pd.Series) -> str:
    cid = row.check_id
    if cid in ("C01", "C02", "C03", "C04", "R01"):
        return "missing_data"
    if cid == "S01":
        return "conflict"
    if cid == "S02":
        if row.field in LABEL_KINDS:
            return "unrecognised_label"
        if row.field == "default_bottle_size_used":
            return "assumption"
        return "automatic_correction" if row.severity == "info" else "data_anomaly"
    return "data_anomaly"


def _item_id(*parts) -> str:
    return "V-" + hashlib.sha1("|".join(map(str, parts)).encode()).hexdigest()[:8]


def build_validation_log(findings: pd.DataFrame, lineage: pd.DataFrame, quality_cfg: dict,
                         assumptions_cfg: dict | None = None) -> pd.DataFrame:
    if assumptions_cfg is None:
        p = ROOT / "config" / "assumptions.yaml"
        assumptions_cfg = yaml.safe_load(p.read_text(encoding="utf-8")) if p.exists() else {}
    owners = quality_cfg.get("owner_by_check", {})
    rows = []

    # 1) findings from the quality checks
    for _, f in findings.iterrows():
        cat = _category(f)
        owner = owners.get(f.check_id, "consultant")
        if f.check_id == "S02":  # labels / vocabulary: the consultant fixes the config; data gaps: the client
            owner = "consultant" if cat in ("unrecognised_label", "automatic_correction") else "client"
        rows.append(dict(
            item_id=_item_id(cat, f.check_id, f.table, f.key, f.field, f.message),
            category=cat, severity=f.severity, owner=owner,
            status="to_validate" if f.severity in ("blocking", "warning") else "for_information",
            table=f.table, key=f.key, field=f.field, current_value=f.value,
            description=f"[{f.check_id}] {f.message}", suggested_action=f.action, rows_affected=1, affected_keys=f.key))

    # 2) assumptions applied during ingestion: one item per (rule, value)
    lin = lineage[lineage.source_type == "assumption"] if len(lineage) else lineage
    fill = (assumptions_cfg or {}).get("fill", {}) or {}
    # values as text: 1.0 and True hash alike in Python, so a mixed column would merge them into one group
    lin = lin.assign(value=lin["value"].map(lambda v: "" if v is None else str(v))) if len(lin) else lin
    for (table, field, value, source_id), g in lin.groupby(["table", "field", "value", "source_id"], sort=True):
        target = str(source_id).split(":", 1)[-1]
        rule = fill.get(target, {})
        keys = sorted(g.key.astype(str))
        rows.append(dict(
            item_id=_item_id("assumption", table, field, value),
            category="assumption", severity="warning", owner=rule.get("owner", "consultant"), status="to_validate",
            table=table, key=f"{len(keys)} rows", field=field, current_value=str(value),
            description=f"Assumption {field} = {value}. {rule.get('rationale', '')}".strip(),
            suggested_action="Confirm the value, or provide the actual data",
            rows_affected=len(keys), affected_keys=", ".join(keys)))

    # 3) manual corrections applied during ingestion (source_type consultant_correction): one item each
    man = lineage[lineage.source_type == "consultant_correction"] if len(lineage) else lineage
    # An AI-assisted estimate accepted by the consultant (rule A22, validated 2026-12-22) stays visible as an ESTIMATE:
    # warning, owner client, to validate — until the client confirms it or provides the actual figure.
    for _, m in man.iterrows():
        value = "" if m.value is None else str(m.value)
        est = is_estimate(m.ref)
        rows.append(dict(
            item_id=_item_id("manual_correction", m.table, m.key, m.field, value),
            category="manual_correction", severity="warning" if est else "info",
            owner="client" if est else "consultant", status="to_validate" if est else "for_information",
            table=m.table, key=str(m.key), field=m.field, current_value=value,
            description=(f"ESTIMATE (AI-assisted, to confirm with the client) {m.field} = {value} ({m.source_id}) "
                         f"{m.ref}" if est else f"Manual correction {m.field} = {value} ({m.source_id}) {m.ref}"),
            suggested_action=("Ask the client to confirm this estimate or to provide the actual figure" if est
                              else "Check the correction is documented and agreed with the client"),
            rows_affected=1, affected_keys=str(m.key)))

    log = pd.DataFrame(rows, columns=COLUMNS)
    for c in ("decision", "validated_by", "validation_date"):
        log[c] = ""
    order = {"blocking": 0, "warning": 1, "info": 2}
    cat_order = {"missing_data": 0, "assumption": 1, "conflict": 2, "unrecognised_label": 3, "data_anomaly": 4,
                 "automatic_correction": 5,
                 "manual_correction": 6}
    log = log.sort_values(["severity", "category", "table", "key"],
                          key=lambda s: s.map(order) if s.name == "severity"
                          else s.map(cat_order) if s.name == "category" else s).reset_index(drop=True)
    return log.drop_duplicates("item_id")


def summary(log: pd.DataFrame) -> pd.DataFrame:
    return (log.groupby(["category", "owner", "status"]).agg(items=("item_id", "size"),
                                                             rows_affected=("rows_affected", "sum"))
            .reset_index())
