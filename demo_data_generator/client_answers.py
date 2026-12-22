"""Simulates the client's second data delivery: answers to the round-1 VALIDATION_LOG.

Real projects never get complete data in one go: the consultant sends the validation log back to the
client, who answers most open points a few weeks later. This module plays the client:

1. it rebuilds the round-1 view (ingestion WITHOUT the sources tagged `delivery: round2` in
   config/mapping.yaml, then quality control) to get the round-1 VALIDATION_LOG;
2. it answers the items of category `missing_data` and `conflict` with values taken from data/truth
   (the client "knows" the right value), with realistic imperfection:
   - a few items stay unanswered ("to follow") — only warnings, never a blocking item;
   - volumes partly in 9 L cases, bottle sizes in cl, liquid types written "Gold" / "Crystal",
     bulk rates in EUR/hl/km, some sites written by name instead of code;
   - the product-master rows of the products that were absent from the master;
3. it writes data/raw/08_Client_answers_round2.xlsx (one sheet per target table + a cover sheet) and
   data/truth/_client_answers_manifest.json (what was answered, for the tests only).

Nothing here touches the consolidated data: the answers flow through ingestion like any client file,
with lineage. Values the client does not provide (e.g. `complexity_coef`, a consultant assumption) are
derived by the existing rules once their inputs are known (rule A16).

Usage (from the repo root, after `python -m demo_data_generator.messy`):
    python -m demo_data_generator.client_answers
"""
from __future__ import annotations

import json
import tempfile
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from backend.ingestion.engine import run as ingest
from backend.ingestion.export import write_consolidated
from backend.model.io import load_consolidated
from backend.paths import data_dir, display, sub
from backend.quality.report import run_quality

ROOT = Path(__file__).resolve().parents[1]
OUT_NAME = "08_Client_answers_round2.xlsx"
ANSWERED_CATEGORIES = ("missing_data", "conflict")
N_UNANSWERED = 3                                    # warnings left "to follow" by the client
# Fields the client is not expected to provide: derived by a validated rule once their inputs are known
DERIVED_FIELDS = {("products", "complexity_coef"): "derived by rule A16 from quality and liquid type"}

# answer sheet → (target table, column of each target field)
SHEETS = {
    "Sites": ("sites", {"site_id": "Site", "fixed_cost_eur": "Fixed costs FY25 (EUR)",
                        "closure_cost_eur": "Closure cost estimate (EUR)"}),
    "Products": ("products", {"product_id": "Item code", "brand": "Brand", "quality": "Quality",
                              "category": "Category", "liquid_type": "Liquid type", "distillery_id": "Distillery",
                              "liters_per_bottle": "Avg bottle size", "origin_tag": "Origin tag"}),
    "Lines": ("lines", {"site_id": "Site", "line_id": "Line", "liquid_type": "Liquid type",
                        "capacity_bottles": "Annual capacity (btl)", "fixed_cost_eur": "Line fixed cost (EUR)",
                        "variable_conversion_cost_eur_per_bottle": "Variable conversion cost (EUR/btl)"}),
    "Dry goods": ("dry_goods_cost", {"region": "Region", "quality": "Quality", "glass_eur": "Glass",
                                     "carton_eur": "Carton", "closure_eur": "Closure", "label_eur": "Label"}),
    "Transport rates": ("transport_rates", {"region": "Region", "flow_type": "Flow",
                                            "cost_per_km_per_unit": "Rate", "unit": "Unit"}),
    "Sales": ("demand", {"product_id": "Item code", "market_id": "Country", "bottles": "Volume"}),
    "Volumes": ("baseline_allocation", {"site_id": "Site", "product_id": "Item code", "bottles": "Volume"}),
}
TABLE_SHEET = {t: name for name, (t, _) in SHEETS.items()}
KEY_FIELDS = {"sites": ("site_id",), "products": ("product_id",), "lines": ("site_id", "line_id"),
              "dry_goods_cost": ("region", "quality"), "transport_rates": ("region", "flow_type"),
              "demand": ("product_id", "market_id"), "baseline_allocation": ("product_id", "site_id")}


def round1_validation_log(root: Path = ROOT) -> pd.DataFrame:
    """The VALIDATION_LOG the consultant sent to the client after round 1 (round-2 sources excluded)."""
    res = ingest(root / "config" / "mapping.yaml", root, exclude_deliveries=("round2",))
    with tempfile.TemporaryDirectory() as tmp:
        path = write_consolidated(res, Path(tmp) / "round1.xlsx")
        rep = run_quality(load_consolidated(path), decisions_path=None)
    return rep.validation_log


def _truth(root: Path) -> dict[str, pd.DataFrame]:
    t = sub(data_dir(root), "truth")
    return {name: pd.read_csv(t / f"{name}.csv", keep_default_na=False, na_values=[""])
            for name in ("sites", "products", "lines", "dry_goods_cost", "transport_rates", "demand",
                         "baseline_allocation")}


def _truth_row(truth: dict, table: str, key: str) -> pd.Series | None:
    df = truth[table]
    keys = {"sites": ["site_id"], "products": ["product_id"], "lines": ["line_id"],
            "dry_goods_cost": ["region", "quality"], "transport_rates": ["region", "flow_type"],
            "demand": ["product_id", "market_id"], "baseline_allocation": ["product_id", "site_id"]}[table]
    parts = key.split("|")
    if len(parts) != len(keys):
        return None
    m = np.logical_and.reduce([df[k].astype(str) == v for k, v in zip(keys, parts)])
    return df[m].iloc[0] if m.any() else None


def build_answers(log: pd.DataFrame, truth: dict, seed: int = 8) -> tuple[dict[str, pd.DataFrame], dict]:
    rng = np.random.default_rng(seed)
    items = log[log.category.isin(ANSWERED_CATEGORIES)].copy()

    # the client leaves a few warnings for later — never a blocking item
    warnings = items[(items.severity != "blocking") & (items.category == "conflict")]
    pending_ids = set(rng.choice(warnings.item_id.to_numpy(), size=min(N_UNANSWERED, len(warnings)),
                                 replace=False)) if len(warnings) else set()

    answers: dict[tuple[str, str], dict] = {}   # (table, key) → {field: value, "_items": [...]}
    manifest: dict[str, Any] = dict(answered=[], derived=[], unanswered=[], master_rows=[])

    def answer(table, key, field, value, item_id):
        a = answers.setdefault((table, key), {"_items": []})
        a[field] = value
        if item_id not in a["_items"]:
            a["_items"].append(item_id)

    for _, it in items.iterrows():
        base = dict(item_id=it.item_id, category=it.category, severity=it.severity, table=it.table, key=it.key,
                    field=it.field if isinstance(it.field, str) else "")
        if it.item_id in pending_ids:
            manifest["unanswered"].append({**base, "reason": "to follow (client)"})
            continue
        if it.description.startswith("[R01]"):         # product absent from the master: send the master row
            row = _truth_row(truth, "products", it.key)
            if row is None:
                manifest["unanswered"].append({**base, "reason": "not in truth"})
                continue
            given = [f for f in ("brand", "quality", "category", "liquid_type", "distillery_id", "liters_per_bottle",
                                 "origin_tag") if pd.notna(row[f])]   # no origin tag for most products
            for f in given:
                answer("products", it.key, f, row[f], it.item_id)
            if it.key not in manifest["master_rows"]:
                manifest["master_rows"].append(it.key)
            manifest["answered"].append({**base, "answer_table": "products", "answer_key": it.key,
                                         "answer_fields": given})
            continue
        if (it.table, base["field"]) in DERIVED_FIELDS:
            manifest["derived"].append({**base, "reason": DERIVED_FIELDS[(it.table, base["field"])]})
            continue
        row = _truth_row(truth, it.table, it.key)
        if it.description.startswith("[C02]"):          # whole row missing in a cost table
            fields = [c for c in SHEETS[TABLE_SHEET[it.table]][1] if c not in ("region", "quality", "flow_type")]
        else:
            fields = [base["field"]]
        if row is None or any(pd.isna(row.get(f)) for f in fields):
            manifest["unanswered"].append({**base, "reason": "not in truth"})
            continue
        for f in fields:
            answer(it.table, it.key, f, row[f], it.item_id)
        manifest["answered"].append({**base, "answer_table": it.table, "answer_key": it.key, "answer_fields": fields})

    sheets: dict[str, list[dict[str, Any]]] = {name: [] for name in SHEETS}
    site_names = truth["sites"].set_index("site_id").name
    lpb = truth["products"].set_index("product_id").liters_per_bottle
    for (table, key), a in sorted(answers.items()):
        sheet = TABLE_SHEET[table]
        cols = SHEETS[sheet][1]
        rec: dict[str, Any] = {c: None for c in cols.values()}
        parts = key.split("|")
        if table == "sites":
            rec["Site"] = site_names[key] if rng.random() < 0.3 else key
        elif table == "products":
            rec["Item code"] = key
        elif table == "lines":
            sid = key.rsplit("_L", 1)[0]
            rec["Site"] = site_names[sid] if rng.random() < 0.3 else sid
            rec["Line"] = f"Line {key.rsplit('_L', 1)[1]}"
        elif table in ("dry_goods_cost", "transport_rates"):
            rec[cols["region"]] = parts[0]
            rec[cols["quality" if table == "dry_goods_cost" else "flow_type"]] = parts[1]
        elif table == "demand":
            rec["Item code"], rec["Country"] = parts[0], parts[1].removeprefix("MKT_")
        elif table == "baseline_allocation":
            rec["Item code"], rec["Site"] = parts[0], parts[1]
        for f, v in a.items():
            if f == "_items" or f in KEY_FIELDS[table]:
                continue
            if f == "liquid_type":
                v = {"aged": rng.choice(["Aged", "Gold"]), "clear": rng.choice(["Clear", "Crystal"])}[v]
            elif f == "liters_per_bottle" and rng.random() < 0.5:
                v = f"{round(v * 100):g}cl"
            elif f == "cost_per_km_per_unit":   # bulk rates quoted per hl, as in the round-1 file
                if parts[1] == "bulk":
                    v, rec["Unit"] = round(v * 100, 6), "EUR/hl/km"
                else:
                    rec["Unit"] = "EUR/btl/km"
            elif f == "unit":
                continue
            rec[cols[f]] = v
        if table in ("demand", "baseline_allocation"):
            pid = parts[0]
            if rng.random() < 0.25 and pid in lpb.index:   # some answers in 9 L cases
                rec["Volume"], rec["Unit"] = round(rec["Volume"] * lpb[pid] / 9, 1), "cs9L"
            else:
                rec["Unit"] = "btl"
        rec["Answer to item(s)"] = ", ".join(a["_items"])
        rec["Client comment"] = ("Confirmed value — the template was wrong" if any(
            i in set(items[items.category == "conflict"].item_id) for i in a["_items"]) else "")
        sheets[sheet].append(rec)
    out = {}
    for name, recs in sheets.items():
        names = list(SHEETS[name][1].values())
        if name in ("Sales", "Volumes"):
            names = names + ["Unit"]
        out[name] = pd.DataFrame(recs, columns=list(dict.fromkeys(names + ["Answer to item(s)", "Client comment"])))

    n_items = len(items)
    cover = [("Maison Arventis Spirits — answers to the validation log, round 2 (fictional data)", ""),
             ("Items received", n_items),
             ("Items answered", len(manifest["answered"])),
             ("Items resolved by a rule once inputs are given", len(manifest["derived"])),
             ("Items still open (to follow)", len(manifest["unanswered"])), ("", "")]
    cover += [(f"Open: {u['item_id']}", f"{u['table']} {u['key']} {u['field']} — {u['reason']}")
              for u in manifest["unanswered"]]
    out = {"Cover": pd.DataFrame(cover, columns=["Item", "Detail"]), **out}
    manifest["summary"] = dict(items=n_items, answered=len(manifest["answered"]), derived=len(manifest["derived"]),
                               unanswered=len(manifest["unanswered"]))
    return out, manifest


def generate(root: Path = ROOT, seed: int = 8) -> dict:
    root = Path(root)
    from .messy import check_safe_target
    check_safe_target(data_dir(root))
    log = round1_validation_log(root)
    sheets, manifest = build_answers(log, _truth(root), seed)
    path = sub(data_dir(root), "raw") / OUT_NAME
    with pd.ExcelWriter(path, engine="openpyxl") as xw:
        for name, df in sheets.items():
            df.to_excel(xw, sheet_name=name, index=False)
    mpath = sub(data_dir(root), "truth") / "_client_answers_manifest.json"
    mpath.write_text(json.dumps(manifest, indent=1, default=str), encoding="utf-8")
    return dict(path=path, manifest=manifest)


def main():
    res = generate()
    s = res["manifest"]["summary"]
    print(f"Client answers (round 2): {display(res['path'])}")
    print(f"  items of category missing_data / conflict : {s['items']}")
    print(f"  answered                                  : {s['answered']}")
    print(f"  resolved by a rule once inputs are given  : {s['derived']}")
    print(f"  still open (warnings only)                : {s['unanswered']}")
    print("Next step: python -m backend.ingestion.run")


if __name__ == "__main__":
    main()
