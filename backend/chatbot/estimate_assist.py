"""Gap-bridging hypotheses for missing data (VALIDATION_LOG category missing_data, rule A22, validated 2026-12-22).

For a missing non-key numeric value of an existing row (a cost, a capacity…), the LLM chooses a METHOD from the
allow-list of config/ai_assistant.yaml (`estimates.methods`) and the PEERS (comparable rows of the same table),
writes the rationale, a confidence and the question to ask the client. It never provides the number: the value is
computed HERE, deterministically, from the consolidated data (`compute`); any value in the LLM's answer is
ignored. Nothing is written by the suggestion: `accept` (the consultant's explicit act) recomputes the value and
records it as a consultant correction (rule A21) whose reason starts with `AI-assisted estimate:`, so it is traced
in `_lineage` and listed in VALIDATION_LOG as an ESTIMATE to confirm with the client.

Data sent to the provider: the target row (key and descriptive fields), the candidate peer rows (key,
descriptive fields, the value of the missing field and the ratio drivers), the allowed methods. This is client
data: only fictional data with a personal key; real client data only through the corporate-approved gateway.
"""
from __future__ import annotations

import statistics
from datetime import datetime
from pathlib import Path
from typing import Any

import pandas as pd

from backend.ingestion import corrections as corr
from backend.model.schemas import TABLES

from .assist_common import NOTE, ask, confidence
from .config import LLMSettings
from .translator import ProposalError

NUMERIC = ("float", "int")


def _key(df: pd.DataFrame, cols) -> pd.Series:
    return df[list(cols)].astype(str).agg("|".join, axis=1) if len(df) else pd.Series(dtype=str)


def _num(v) -> float | None:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return None if pd.isna(x) else x


def _round(v: float, digits: int) -> float:
    return float(f"{v:.{digits}g}")


def drivers(data, table: str) -> pd.DataFrame:
    """Ratio drivers per row key (index): derived from the consolidated data."""
    spec = TABLES[table]
    df = data[table]
    out = pd.DataFrame(index=_key(df, spec.key))
    if table == "sites":
        ln, ba = data["lines"], data["baseline_allocation"]
        cap = ln.groupby("site_id").capacity_bottles.sum(min_count=1) if len(ln) else pd.Series(dtype=float)
        vol = ba.groupby("site_id").bottles.sum(min_count=1) if len(ba) else pd.Series(dtype=float)
        out["line_capacity_bottles"] = cap.reindex(out.index).values
        out["baseline_bottles"] = vol.reindex(out.index).values
    elif table == "lines":
        out["capacity_bottles"] = pd.to_numeric(df.capacity_bottles, errors="coerce").values
    return out


class Target:
    def __init__(self, data, item: dict):
        self.table, self.key, self.field = str(item.get("table") or ""), str(item.get("key") or ""), \
            str(item.get("field") or "")
        if item.get("category") != "missing_data":
            raise ProposalError("only missing_data items can be estimated")
        if self.table not in TABLES:
            raise ProposalError(f"unknown table '{self.table}'")
        self.spec = TABLES[self.table]
        if not self.field or self.field not in self.spec.fields:
            raise ProposalError("this item is a missing ROW, not a missing value: a correction never creates a row "
                                "— ask the client")
        if self.field in self.spec.key or self.spec.fields[self.field] not in NUMERIC:
            raise ProposalError(f"{self.table}.{self.field} is not a numeric non-key field: no estimate")
        df = data[self.table]
        keys = _key(df, self.spec.key)
        hit = df[keys.values == self.key]
        if hit.empty:
            raise ProposalError(f"row '{self.key}' not found in {self.table}")
        self.row = hit.iloc[0]
        if _num(self.row[self.field]) is not None:
            raise ProposalError(f"{self.table}.{self.field} of {self.key} is no longer missing — rerun the quality "
                                "checks")
        self.df, self.keys = df, keys
        self.drv = drivers(data, self.table)


def _desc_cols(spec) -> list[str]:
    return [f for f, d in spec.fields.items() if d == "str" and f not in spec.key]


def candidate_peers(t: Target, cfg: dict, data) -> pd.DataFrame:
    """Rows of the same table with a value, sharing `same_as_target` fields; closest first (country, region)."""
    df = t.df.assign(_k=t.keys.values)
    df = df[(df._k != t.key) & pd.to_numeric(df[t.field], errors="coerce").notna()]
    for f in cfg.get("same_as_target", {}).get(t.table, []):
        df = df[df[f].astype(str) == str(t.row[f])]
    if t.table == "lines":
        site = data["sites"].set_index("site_id")
        df = df.assign(country=df.site_id.map(site.country), region=df.site_id.map(site.region))
        tgt_country = site.country.get(t.row.site_id)
        tgt_region = site.region.get(t.row.site_id)
    else:
        tgt_country, tgt_region = t.row.get("country"), t.row.get("region")
    rank = pd.Series(2, index=df.index)
    if "region" in df:
        rank[df.region.astype(str) == str(tgt_region)] = 1
    if "country" in df:
        rank[df.country.astype(str) == str(tgt_country)] = 0
    return df.assign(_rank=rank).sort_values(["_rank", "_k"]).head(cfg.get("max_peers_sent", 40))


def _row_line(t: Target, r, drv_cols: list[str], with_value: bool) -> str:
    parts = [f"key {r['_k'] if '_k' in r else t.key}"]
    cols = _desc_cols(t.spec) + [c for c in ("country", "region") if c in r and c not in t.spec.fields]
    parts += [f"{c}={r[c]}" for c in cols if c in r and pd.notna(r[c]) and str(r[c]) != ""]
    k = r["_k"] if "_k" in r else t.key
    for c in drv_cols:
        v = _num(t.drv[c].get(k)) if c in t.drv else None
        if v is not None:
            parts.append(f"{c}={v:.6g}")
    if with_value:
        parts.append(f"{t.field}={float(r[t.field]):.6g}")
    return "; ".join(parts)


def build_prompt(t: Target, peers: pd.DataFrame, cfg: dict, data, bench_ok: bool) -> tuple[str, str]:
    methods = cfg.get("methods", {})
    drv_cols = cfg.get("ratio_drivers", {}).get(t.table, [])
    bench = f"{t.table}.{t.field}" in cfg.get("benchmark_fields", {}) and bench_ok
    allowed = [m for m in methods if m != "benchmark_value" or bench]
    system = "\n".join([
        "You propose a HYPOTHESIS to bridge a missing value in the data of a spirits bottling network. You only "
        "choose the method and the comparable rows (peers) and explain why; the tool computes the number itself. "
        "A consultant accepts or rejects the hypothesis and the client confirms it later.",
        "Allowed methods:",
        *[f"- {m}: {methods[m].get('description', '')} (min peers: {methods[m].get('min_peers', 0)})" for m in allowed],
        f"Drivers allowed for ratio_to_peers: {', '.join(drv_cols) or 'none (do not use ratio_to_peers)'}.",
        "Choose peers ONLY among the candidate keys listed, the most comparable ones (same country / region / size). "
        "Do NOT give a value. If no method is sensible, still pick the best one but set a low confidence and say so.",
        "Answer with ONE JSON object only, no prose, no code fence:",
        '{"method": "...", "peers": ["key", ...], "driver": "..." or null, "rationale": "one or two sentences", '
        '"confidence": 0-1, "question_to_client": "the question to ask the client to get the actual figure"}',
    ])
    user = "\n".join([
        f"Missing value: {t.table}.{t.field} for key {t.key}.",
        "Target row: " + _row_line(t, t.row, drv_cols, with_value=False),
        f"Candidate peers ({len(peers)}):",
        *[_row_line(t, r, drv_cols, with_value=True) for _, r in peers.iterrows()],
    ])
    return system, user


def _benchmark(t: Target, cfg: dict, bench) -> tuple[float, str]:
    spec = cfg.get("benchmark_fields", {}).get(f"{t.table}.{t.field}")
    if spec is None:
        raise ProposalError(f"no benchmark is defined for {t.table}.{t.field}")
    if bench is None:
        raise ProposalError("the benchmark database is not available (data/benchmarks)")
    tab = bench[spec["table"]]
    arche = str(t.row[spec["archetype_from"]]) if spec.get("archetype_from") else None
    row = tab[tab.archetype.astype(str) == arche] if arche is not None else tab
    v = _num(row[spec["field"]].iloc[0]) if len(row) else None
    if v is None:
        raise ProposalError(f"benchmark {spec['table']}.{spec['field']} not available for {arche}")
    formula = f"benchmark {spec['table']}.{spec['field']}[{arche}] = {v:,.0f}"
    if spec.get("times_country_cost_index"):
        re_ = bench["real_estate"]
        c = re_[re_.country.astype(str) == str(t.row.get("country"))]
        idx = _num(c.country_cost_index.iloc[0]) if len(c) else None
        if idx is None:
            raise ProposalError(f"country cost index not available for {t.row.get('country')}")
        formula += f" × country cost index {t.row.get('country')} {idx:g}"
        v *= idx
    return v, formula


def compute(t: Target, method: str, peers: list[str], driver: str | None, cfg: dict, bench=None) -> dict:
    """The estimate, computed by our code only. ProposalError when the method cannot be applied."""
    methods = cfg.get("methods", {})
    if method not in methods:
        raise ProposalError(f"method '{method}' is not allowed (allowed: {', '.join(methods)})")
    digits = int(cfg.get("significant_digits", 4))
    peers = [str(p) for p in (peers or [])]
    pos = dict(zip(t.keys.values, t.df.index))
    errors = []
    for p in peers:
        if p == t.key:
            errors.append(f"peer '{p}' is the target row itself")
        elif p not in pos:
            errors.append(f"peer '{p}' is not a key of {t.table}")
        elif _num(t.df.at[pos[p], t.field]) is None:
            errors.append(f"peer '{p}' has no {t.field} either")
    for f in cfg.get("same_as_target", {}).get(t.table, []):
        errors += [f"peer '{p}' has another {f}" for p in peers if p in pos and
                   str(t.df.at[pos[p], f]) != str(t.row[f])]
    if len(set(peers)) < methods[method].get("min_peers", 0):
        errors.append(f"{method} needs at least {methods[method].get('min_peers', 0)} distinct peers")
    if errors:
        raise ProposalError("the hypothesis cannot be computed", errors)
    peers = list(dict.fromkeys(peers))
    used: list[dict[str, Any]] = [dict(key=p, value=float(t.df.at[pos[p], t.field])) for p in peers]
    vals = [float(u["value"]) for u in used]
    if method == "benchmark_value":
        v, formula = _benchmark(t, cfg, bench)
        used = []
    elif method in ("peer_median", "peer_mean"):
        v = statistics.median(vals) if method == "peer_median" else statistics.fmean(vals)
        formula = f"{'median' if method == 'peer_median' else 'mean'} of {t.field} over {len(vals)} peers"
    else:   # ratio_to_peers
        allowed = cfg.get("ratio_drivers", {}).get(t.table, [])
        if driver not in allowed:
            raise ProposalError("the hypothesis cannot be computed",
                                [f"driver '{driver}' is not allowed for {t.table} (allowed: {', '.join(allowed) or 'none'})"])
        td = _num(t.drv[driver].get(t.key))
        if td is None or td <= 0:
            raise ProposalError("the hypothesis cannot be computed", [f"the target row has no {driver}"])
        ratios = []
        for u in used:
            d = _num(t.drv[driver].get(u["key"]))
            if d is None or d <= 0:
                errors.append(f"peer '{u['key']}' has no {driver}")
            else:
                u["driver"] = d
                ratios.append(float(u["value"]) / d)
        if errors:
            raise ProposalError("the hypothesis cannot be computed", errors)
        r = statistics.median(ratios)
        v = td * r
        formula = f"{driver} of the target {td:,.0f} × median {t.field}/{driver} of {len(ratios)} peers ({r:.6g})"
    value = _round(v, digits)
    return dict(value=value, formula=f"{formula} = {value:,.{max(0, 2 if abs(value) < 100 else 0)}f} "
                                     f"(rounded to {digits} significant digits)", peers=used)


def suggest_estimate(data, item: dict, settings: LLMSettings, cfg: dict, bench=None) -> dict:
    ecfg = cfg.get("estimates", {})
    t = Target(data, item)
    peers = candidate_peers(t, ecfg, data)
    if peers.empty and f"{t.table}.{t.field}" not in ecfg.get("benchmark_fields", {}):
        raise ProposalError(f"no comparable row with a {t.field} in {t.table}: ask the client")
    system, user = build_prompt(t, peers, ecfg, data, bench is not None)

    def check(obj):
        try:
            res = compute(t, str(obj.get("method") or ""), obj.get("peers") or [], obj.get("driver"), ecfg, bench)
        except ProposalError as e:
            return None, e.errors or [str(e)]
        return res, []

    res, obj, attempts = ask(settings, system, user, check, "estimate hypothesis", max_tokens=800)
    method = str(obj.get("method"))
    return dict(item_id=item["item_id"], table=t.table, key=t.key, field=t.field, method=method,
                method_description=ecfg.get("methods", {}).get(method, {}).get("description", ""),
                driver=obj.get("driver") if method == "ratio_to_peers" else None,
                peers=res["peers"], value=res["value"], formula=res["formula"],
                confidence=confidence(obj.get("confidence")), rationale=str(obj.get("rationale") or "")[:500],
                question_to_client=str(obj.get("question_to_client") or "")[:300],
                assistant_value_ignored="value" in obj, attempts=attempts, model=settings.model,
                candidates_sent=len(peers),
                note=NOTE + " The value is computed by the tool from the consolidated data, never by the assistant. "
                            "'Accept' records it as a consultant correction tagged as an estimate to confirm.")


def reason_text(method: str, rationale: str, formula: str, question: str, model: str) -> str:
    r = f"{corr.ESTIMATE_PREFIX} {method} — {' '.join(str(rationale).split())[:300]} | {formula}"
    if question:
        r += f" | to confirm with the client: {' '.join(str(question).split())[:200]}"
    if model:
        r += f" | model {model}"
    return r


def accept(data, item: dict, method: str, peers: list[str], driver: str | None, rationale: str, question: str,
           author: str, corrections_path: Path, cfg: dict, bench=None, model: str = "") -> dict:
    """Recomputes the value (whatever the browser sends), then appends the correction (rule A21)."""
    if not (author or "").strip():
        raise ProposalError("author is required")
    t = Target(data, item)
    res = compute(t, method, peers, driver if method == "ratio_to_peers" else None, cfg.get("estimates", {}), bench)
    value = f"{res['value']:.10g}"
    try:
        row: dict[str, Any] = corr.append(corrections_path, t.table, t.key, t.field, value, author,
                                          reason_text(method, rationale or "no rationale", res["formula"], question,
                                                      model),
                                          timestamp=datetime.now().isoformat(timespec="seconds"))
    except corr.CorrectionError as e:
        raise ProposalError(str(e)) from e
    return dict(row, value=res["value"], formula=res["formula"],
                note="Saved in config/manual_corrections.csv as an AI-assisted estimate — applied at the next data "
                     "pipeline run, traced in _lineage and listed in VALIDATION_LOG as an estimate to confirm with "
                     "the client.")
