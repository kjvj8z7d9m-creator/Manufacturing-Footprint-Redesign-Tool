"""Mapping suggestion for a raw client file not described in config/mapping.yaml (rule A22, validated 2026-12-22).

`preview_file` reads the sheet names, the header row (found by our code) and a few sample rows (values
truncated). `suggest_mapping` sends them with the target data contract to the LLM and checks the answer
server-side against the contract (`backend/model/schemas.py`) and the REAL headers of the file; an invalid
answer is sent back once, a second failure is an error. Nothing is written: `accept_mapping` (the consultant's
explicit act) re-checks the entries and appends them to config/mapping.yaml with a comment naming who accepted
them. The ingestion is then rerun by the consultant as usual.

Data sent to the provider: file and sheet names, column headers, `sample_rows` rows of values per sheet (each
truncated to `max_cell_chars`), the data contract and the column-rule syntax.
"""
from __future__ import annotations

import csv
import io
import json
import re
from pathlib import Path
from typing import Any

import pandas as pd
import yaml
from openpyxl import load_workbook

from backend.ingestion import config_writers as cw
from backend.model.schemas import TABLES

from .assist_common import NOTE, ask, confidence, load_cfg, text_list
from .config import LLMSettings
from .translator import ProposalError

RULE_KEYS = {"from", "resolve", "site_type", "parse", "multiply", "scale_by_sheet", "abs", "unit_from", "convert",
             "compute", "annual", "rate", "hours", "line_label", "const", "convert_unit_label", "why"}
COLUMN_REFS = ("from", "unit_from", "annual", "rate", "hours", "line_label")
RESOLVE = {"site", "product", "market", "vocab:quality", "vocab:category", "vocab:liquid_type", "vocab:flow_type"}
SITE_TYPES = {"bottling", "distillery", "dc"}
PARSE = {"float", "liters", "str", "int", "bool"}
CONVERT = {"volume_to_bottles", "rate"}

# Rule "no invented data" (A22): the assistant maps columns that exist; it never supplies a number of its own.
# Only plain unit factors may be proposed, and numeric constants only for the fields listed in
# config/ai_assistant.yaml → mapping.simple_constants (empty by default).
_MAP_CFG = load_cfg().get("mapping") or {}
ALLOWED_FACTORS: tuple[float, ...] = tuple(float(x) for x in _MAP_CFG.get(
    "allowed_factors", [1000, 1_000_000, 0.001, 0.000001, 100, 0.01]))
SIMPLE_CONSTANTS: frozenset[str] = frozenset(_MAP_CFG.get("simple_constants") or [])

def hypothesis_kind(table: str, field: str, rule: dict) -> str | None:
    """'numeric constant' / 'conversion factor' when the rule brings a number that is not in the file."""
    ftype = TABLES[table].fields.get(field, "str") if table in TABLES else "str"
    if "const" in rule and ftype in ("float", "int") and f"{table}.{field}" not in SIMPLE_CONSTANTS:
        return "numeric constant"
    m = rule.get("multiply")
    if isinstance(m, (int, float)) and not isinstance(m, bool) and m > 0 and \
            not any(abs(m - f) <= 1e-12 * max(1.0, f) for f in ALLOWED_FACTORS):
        return "conversion factor"
    return None


def find_hypotheses(sources: list[dict]) -> list[dict]:
    """Every hypothesis of the entries, keyed '<source id>.<field>' — each must be confirmed to accept."""
    out = []
    for s in sources:
        for f, rule in (s.get("columns") or {}).items():
            kind = hypothesis_kind(s.get("table", ""), f, rule) if isinstance(rule, dict) else None
            if kind:
                out.append(dict(key=f"{s.get('id')}.{f}", source_id=s.get("id"), table=s.get("table"), field=f,
                                kind=kind, value=rule.get("const", rule.get("multiply")), why=rule.get("why", "")))
    return out


def _strip_why(sources: list[dict]) -> list[dict]:
    return [dict(s, columns={f: ({k: v for k, v in r.items() if k != "why"} if isinstance(r, dict) else r)
                             for f, r in (s.get("columns") or {}).items()}) for s in sources]


RULES_DOC = """Column rule keys (one rule per target field):
  from            source column (exact header)
  resolve         site | product | market | vocab:quality | vocab:category | vocab:liquid_type | vocab:flow_type
  site_type       bottling | distillery | dc   (with resolve: site)
  parse           float | liters | str | int | bool  (liters: bottle sizes such as "70cl")
  multiply        constant factor, e.g. 1000 for a column in kEUR
  scale_by_sheet  true: multiply by the sheet's factor in the source's sheet_scale (e.g. one sheet in kEUR)
  abs             true: costs entered as negatives
  unit_from + convert: volume_to_bottles | rate   conversion driven by a UNIT COLUMN of the file (btl, cs9L, hl,
                  L; EUR/L/km, EUR/hl/km, EUR/btl/km)
  convert_unit_label: rate   (with from: the unit column) writes the target unit label of a rate
  compute: capacity with annual / rate / hours = three column names: annual capacity, or speed x hours
  line_label      a column holding "Line 2": builds line_id = <site_id>_L<n> (needs site_id mapped)
  const           constant value (e.g. site_type stated in the sheet title). A NUMBER that is not in the file is a
                  hypothesis: allowed only with a clear logic in `why`; the consultant confirms each one. Never fill
                  a table with numbers of your own without such a logic — leave the field unmapped and ask instead
  why             the logic of a hypothesis (numeric constant, or a multiply factor that is not 1000 / 0.001 / 100…)
Source keys besides columns: sheet (sheet name, or "*" when every sheet has the same columns), sheet_scale
({sheet: factor}), drop_rows ({column, regex} for total / subtotal rows), dedupe_exact (true)."""


# --------------------------------------------------------------------------- #
# Reading the file
# --------------------------------------------------------------------------- #
def _cell(v, n: int) -> str:
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return ""
    s = str(v).replace("\n", " ").strip()
    return s if len(s) <= n else s[: n - 1] + "…"


def _header_index(rows: list[tuple], scan: int) -> int:
    """The header row = the row (among the first `scan`) with the most text cells; the first one on a tie."""
    best, idx = -1, 0
    for i, r in enumerate(rows[:scan]):
        n = sum(1 for v in r if isinstance(v, str) and v.strip() and not re.fullmatch(r"[\d\s.,%-]+", v))
        if n > best:
            best, idx = n, i
    return idx


def _sheet_view(name: str, rows: list[tuple], cfg: dict) -> dict:
    scan, n, cut, maxc = (cfg.get("header_scan_rows", 10), cfg.get("sample_rows", 5), cfg.get("max_cell_chars", 40),
                          cfg.get("max_columns", 60))
    if not rows:
        return dict(name=name, header_row=0, headers=[], rows=[], empty=True)
    h = _header_index(rows, scan)
    head = rows[h]
    cols = [(j, str(v)) for j, v in enumerate(head) if v is not None and str(v).strip()][:maxc]
    sample = []
    for r in rows[h + 1:]:
        vals = [_cell(r[j] if j < len(r) else None, cut) for j, _ in cols]
        if any(vals):
            sample.append(vals)
        if len(sample) >= n:
            break
    return dict(name=name, header_row=h, headers=[c for _, c in cols], rows=sample, empty=not cols)


def preview_file(path: Path | str, cfg: dict | None = None) -> dict:
    """{file, kind: xlsx|csv, csv: {...} (csv only), sheets: [{name, header_row (0-based), headers, rows}],
    sheets_not_sent}. Read-only, nothing is changed."""
    cfg = cfg or {}
    path = Path(path)
    scan, n = cfg.get("header_scan_rows", 10), cfg.get("sample_rows", 5)
    if path.suffix.lower() == ".csv":
        raw = path.read_bytes()[:65536]
        enc = "utf-8-sig"
        try:
            text = raw.decode(enc)
        except UnicodeDecodeError:
            enc, text = "latin-1", raw.decode("latin-1")
        try:
            sep = csv.Sniffer().sniff(text[:8192], delimiters=";,\t|").delimiter
        except csv.Error:
            sep = ","
        rows = [tuple(r) for r in csv.reader(io.StringIO(text), delimiter=sep)][: scan + n + 1]
        view = _sheet_view("csv", rows, cfg)
        view["header_row"] = 0          # the engine reads CSV headers on the first line
        view["headers"] = [str(v) for v in rows[0] if str(v).strip()] if rows else []
        return dict(file=path.name, kind="csv", csv=dict(sep=sep, decimal="," if sep == ";" else ".", encoding=enc),
                    sheets=[view], sheets_not_sent=[])
    wb = load_workbook(path, read_only=True, data_only=True)
    try:
        names = list(wb.sheetnames)
        sheets = []
        for name in names[: cfg.get("max_sheets", 12)]:
            ws = wb[name]
            rows = [tuple(r) for r in ws.iter_rows(min_row=1, max_row=scan + n + 5, values_only=True)]
            sheets.append(_sheet_view(name, rows, cfg))
    finally:
        wb.close()
    return dict(file=path.name, kind="xlsx", sheets=sheets, sheets_not_sent=names[cfg.get("max_sheets", 12):])


# --------------------------------------------------------------------------- #
# Prompt
# --------------------------------------------------------------------------- #
def _contract() -> str:
    out = []
    for t in TABLES.values():
        fields = ", ".join(f"{f} ({d}{', key' if f in t.key else ''}{', required' if f in t.required else ''})"
                           for f, d in t.fields.items())
        out.append(f"- {t.name}: {t.description}. Fields: {fields}")
    return "\n".join(out)


def _example(mapping: dict) -> str:
    ex = [s for s in mapping.get("sources", []) if s.get("source_type") == "client_raw" and isinstance(s.get("columns"), dict)]
    ex = [s for s in ex if s["id"] in ("raw_capacities", "raw_sales")] or ex[:2]
    return yaml.safe_dump([{k: v for k, v in s.items() if k not in ("file", "delivery")} for s in ex[:2]],
                          sort_keys=False, allow_unicode=True, width=120)


def build_system_prompt(mapping: dict) -> str:
    return "\n".join([
        "You map the sheets of a raw client file (spirits bottling network) to the tables of a data contract. "
        "You only PROPOSE: a consultant reviews and accepts the mapping.",
        "", "Target tables (data contract):", _contract(),
        "", RULES_DOC,
        "", "Example of existing entries (YAML):", _example(mapping),
        "Rules: use ONLY column headers of the file, spelled exactly. Map every key field of the table. Costs in "
        "kEUR → multiply: 1000. A volume in cases / hl / litres can only be converted with a UNIT COLUMN "
        "(unit_from + convert: volume_to_bottles); without one, leave it unmapped and ask in questions. Never invent "
        "a factor or a value. A sheet that matches no table goes in skipped_sheets with a reason.",
        "",
        "Answer with ONE JSON object only, no prose, no code fence:",
        '{"sources": [{"sheet": "...", "table": "...", "columns": {"<target field>": {<rule>}}, '
        '"sheet_scale": {...} or null, "drop_rows": {"column": "...", "regex": "..."} or null, '
        '"dedupe_exact": true|false, "confidence": 0-1, '
        '"unmapped_columns": [{"column": "...", "reason": "..."}], "notes": "..."}], '
        '"skipped_sheets": [{"sheet": "...", "reason": "..."}], "questions": ["question for the consultant"]}',
    ])


def build_user_message(pv: dict) -> str:
    parts = [f"File: {pv['file']} ({pv['kind']})"]
    for s in pv["sheets"]:
        if s.get("empty"):
            parts.append(f"\nSheet '{s['name']}': empty")
            continue
        parts.append(f"\nSheet '{s['name']}' — header on row {s['header_row'] + 1}")
        parts.append("Headers: " + json.dumps(s["headers"], ensure_ascii=False))
        for r in s["rows"]:
            parts.append("Row: " + json.dumps(r, ensure_ascii=False))
    if pv.get("sheets_not_sent"):
        parts.append("\nOther sheets (not sent): " + ", ".join(pv["sheets_not_sent"]))
    return "\n".join(parts)


# --------------------------------------------------------------------------- #
# Validation
# --------------------------------------------------------------------------- #
def _slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", s.lower()).strip("_")[:30] or "x"


def _fix_col(v, headers: list[str], where: str, errors: list[str]):
    if not isinstance(v, str):
        errors.append(f"{where}: must be a column name")
        return v
    if v in headers:
        return v
    near = {h.strip().lower(): h for h in headers}
    if v.strip().lower() in near:
        return near[v.strip().lower()]
    errors.append(f"{where}: column '{v}' not in the file (headers: {', '.join(headers[:25])})")
    return v


def _check_rule(table: str, field: str, rule, headers: list[str], has_scale: bool, errors: list[str]) -> dict:
    where = f"{table}.{field}"
    if not isinstance(rule, dict):
        errors.append(f"{where}: the rule must be an object")
        return {}
    rule = {k: v for k, v in rule.items() if v is not None}
    bad = set(rule) - RULE_KEYS
    if bad:
        errors.append(f"{where}: unknown rule key(s) {', '.join(sorted(bad))}")
    for k in COLUMN_REFS:
        if k in rule:
            rule[k] = _fix_col(rule[k], headers, f"{where}.{k}", errors)
    kinds = [k for k in ("const", "resolve", "compute", "line_label", "convert", "convert_unit_label") if k in rule]
    if len(kinds) > 1:
        errors.append(f"{where}: use only one of {', '.join(kinds)}")
    if not kinds and "from" not in rule:
        errors.append(f"{where}: needs `from` (or const / compute / line_label)")
    if "resolve" in rule:
        if rule["resolve"] not in RESOLVE:
            errors.append(f"{where}: resolve must be one of {', '.join(sorted(RESOLVE))}")
        if "from" not in rule:
            errors.append(f"{where}: resolve needs `from`")
    if "site_type" in rule and rule["site_type"] not in SITE_TYPES:
        errors.append(f"{where}: site_type must be bottling, distillery or dc")
    if "parse" in rule and rule["parse"] not in PARSE:
        errors.append(f"{where}: parse must be one of {', '.join(sorted(PARSE))}")
    if "multiply" in rule and (isinstance(rule["multiply"], bool) or not isinstance(rule["multiply"], (int, float))
                               or rule["multiply"] <= 0):
        errors.append(f"{where}: multiply must be a positive number")
    # A number the file does not contain (a numeric constant, a factor that is not a plain unit factor) is a
    # HYPOTHESIS: allowed only with its logic (`why`), shown apart and confirmed one by one by the consultant.
    if hypothesis_kind(table, field, rule) and len(str(rule.get("why") or "").strip()) < 10:
        errors.append(f"{where}: {hypothesis_kind(table, field, rule)} is a hypothesis — give its logic in `why`, "
                      "or leave the field unmapped and ask the question")
    if "convert" in rule:
        if rule["convert"] not in CONVERT:
            errors.append(f"{where}: convert must be volume_to_bottles or rate")
        if "unit_from" not in rule or "from" not in rule:
            errors.append(f"{where}: convert needs `from` and `unit_from` (the unit column)")
    if "convert_unit_label" in rule and (rule["convert_unit_label"] != "rate" or "from" not in rule):
        errors.append(f"{where}: convert_unit_label must be 'rate', with `from` = the unit column")
    if "compute" in rule:
        if rule["compute"] != "capacity" or not all(k in rule for k in ("annual", "rate", "hours")):
            errors.append(f"{where}: compute must be 'capacity' with annual, rate and hours columns")
    if "line_label" in rule and field != "line_id":
        errors.append(f"{where}: line_label only builds line_id")
    if rule.get("scale_by_sheet") and not has_scale:
        errors.append(f"{where}: scale_by_sheet needs a sheet_scale on the source")
    return rule


def validate_sources(obj: dict, pv: dict, taken_ids: set[str]) -> tuple[list[dict], list[str]]:
    """Mapping entries ready to append (ids generated here), and the errors."""
    errors: list[str] = []
    srcs = obj.get("sources")
    if not isinstance(srcs, list) or not srcs:
        return [], ["`sources` must be a non-empty list (or explain in skipped_sheets why no sheet maps)"] \
            if not obj.get("skipped_sheets") else []
    by_name = {s["name"]: s for s in pv["sheets"] if not s.get("empty")}
    out, ids = [], set(taken_ids)
    for n, s in enumerate(srcs, 1):
        if not isinstance(s, dict):
            errors.append(f"source {n}: must be an object")
            continue
        table = s.get("table")
        if table not in TABLES:
            errors.append(f"source {n}: unknown table '{table}' (tables: {', '.join(TABLES)})")
            continue
        spec = TABLES[table]
        sheets: list[dict]
        if pv["kind"] == "csv":
            sheet = None
            sheets = [by_name["csv"]] if "csv" in by_name else []
        else:
            sheet = s.get("sheet")
            if sheet == "*":
                sheets = list(by_name.values())
                if len({tuple(x["headers"]) for x in sheets}) > 1 or len({x["header_row"] for x in sheets}) > 1:
                    errors.append(f"source {n}: sheet '*' needs every sheet to have the same headers")
            elif sheet in by_name:
                sheets = [by_name[sheet]]
            else:
                errors.append(f"source {n}: sheet '{sheet}' not in the file (sheets: {', '.join(by_name)})")
                continue
        if not sheets:
            errors.append(f"source {n}: nothing to read")
            continue
        headers = sheets[0]["headers"]
        scale = s.get("sheet_scale") or None
        if scale is not None:
            if not isinstance(scale, dict) or not all(k in by_name for k in scale) or \
                    not all(isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0 for v in scale.values()):
                errors.append(f"source {n}: sheet_scale must map sheet names of the file to positive numbers")
        cols = s.get("columns")
        if not isinstance(cols, dict) or not cols:
            errors.append(f"source {n}: columns must be a non-empty object")
            continue
        checked = {}
        for f, rule in cols.items():
            if f not in spec.fields:
                errors.append(f"source {n}: '{f}' is not a field of {table} (fields: {', '.join(spec.fields)})")
                continue
            checked[f] = _check_rule(table, f, rule, headers, scale is not None, errors)
        missing_keys = [k for k in spec.key if k not in checked]
        if missing_keys:
            errors.append(f"source {n}: key field(s) of {table} not mapped: {', '.join(missing_keys)}")
        if "line_id" in checked and "line_label" in checked["line_id"] and "site_id" not in checked:
            errors.append(f"source {n}: line_label needs site_id mapped")
        entry: dict[str, Any] = dict(source_type="client_raw", table=table, file="{raw}/" + pv["file"])
        if pv["kind"] == "csv":
            entry["csv"] = dict(pv["csv"])
        else:
            entry["sheet"] = sheet
            if sheets[0]["header_row"]:
                entry["header_row"] = sheets[0]["header_row"]
        if scale is not None:
            entry["sheet_scale"] = scale
        dr = s.get("drop_rows")
        if dr:
            if not isinstance(dr, dict) or "column" not in dr or "regex" not in dr:
                errors.append(f"source {n}: drop_rows must be {{column, regex}}")
            else:
                col = _fix_col(dr["column"], headers, f"source {n}.drop_rows", errors)
                try:
                    re.compile(str(dr["regex"]))
                except re.error:
                    errors.append(f"source {n}: drop_rows.regex is not a valid regular expression")
                entry["drop_rows"] = dict(column=col, regex=str(dr["regex"]))
        if s.get("dedupe_exact") is True:
            entry["dedupe_exact"] = True
        entry["columns"] = checked
        base = f"ai_{_slug(Path(pv['file']).stem)}" + ("" if sheet in (None, "*") else f"_{_slug(str(sheet))}")
        sid, k = base, 2
        while sid in ids:
            sid, k = f"{base}_{k}", k + 1
        ids.add(sid)
        used = {rule[c] for rule in checked.values() for c in COLUMN_REFS if isinstance(rule.get(c), str)}
        why = {str(u.get("column")): str(u.get("reason") or "") for u in s.get("unmapped_columns") or []
               if isinstance(u, dict)}
        out.append(dict(id=sid, **entry, _meta=dict(
            confidence=confidence(s.get("confidence")), notes=str(s.get("notes") or ""),
            unmapped_columns=[dict(column=h, reason=why.get(h, "not used by the proposal")) for h in headers
                              if h not in used])))
    return out, errors


def _strip_meta(sources: list[dict]) -> list[dict]:
    return [{k: v for k, v in s.items() if k != "_meta"} for s in sources]


def suggest_mapping(path: Path | str, mapping: dict, settings: LLMSettings, cfg: dict) -> dict:
    pv = preview_file(path, cfg)
    if not any(not s.get("empty") for s in pv["sheets"]):
        raise ProposalError("the file has no readable header row")
    taken = {s.get("id") for s in mapping.get("sources", [])}

    def check(obj):
        return validate_sources(obj, pv, taken)

    sources, obj, attempts = ask(settings, build_system_prompt(mapping), build_user_message(pv), check,
                                 "mapping", max_tokens=3000)
    plain = _strip_meta(sources)
    return dict(file=pv["file"], sources=[dict(entry=e, **s["_meta"]) for e, s in zip(plain, sources)],
                hypotheses=find_hypotheses(plain),
                yaml=cw.mapping_block(plain, "<you>") if plain else "",
                skipped_sheets=[dict(sheet=str(x.get("sheet")), reason=str(x.get("reason") or ""))
                                for x in obj.get("skipped_sheets") or [] if isinstance(x, dict)],
                questions=text_list(obj.get("questions")), attempts=attempts, model=settings.model,
                sent=dict(sheets=[s["name"] for s in pv["sheets"]], sample_rows=cfg.get("sample_rows", 5),
                          max_cell_chars=cfg.get("max_cell_chars", 40)),
                note=NOTE + " 'Accept' appends the entries to config/mapping.yaml; then run the data pipeline.")


def accept_mapping(path: Path | str, mapping_path: Path | str, entries: list[dict], author: str, cfg: dict,
                   model: str = "", confirmed: list[str] | None = None) -> dict:
    """Re-checks the entries against the file and the contract (they may have been edited), then appends them."""
    pv = preview_file(path, cfg)
    mapping = yaml.safe_load(Path(mapping_path).read_text(encoding="utf-8")) or {}
    taken = {s.get("id") for s in mapping.get("sources", [])}
    obj = dict(sources=[dict(e, sheet=e.get("sheet"), columns=e.get("columns")) for e in entries])
    checked, errors = validate_sources(obj, pv, taken)
    if errors:
        raise ProposalError("the mapping cannot be accepted", errors)
    if not checked:
        raise ProposalError("nothing to accept")
    plain = _strip_meta(checked)
    hyps = find_hypotheses(plain)
    missing = [h["key"] for h in hyps if h["key"] not in set(confirmed or [])]
    if missing:
        raise ProposalError("confirm each hypothesis before accepting", [f"not confirmed: {k}" for k in missing])
    plain = _strip_why(plain)
    note = f"model {model}; review the entries, then run the data pipeline" if model else \
        "review the entries, then run the data pipeline"
    if hyps:
        note += "; hypotheses confirmed by the author: " + "; ".join(
            f"{h['key']} = {h['value']} ({h['kind']}: {h['why']})" for h in hyps)
    block = cw.append_mapping_sources(mapping_path, plain, author, note)
    return dict(added=[s["id"] for s in plain], yaml=block,
                note="Appended to config/mapping.yaml. Run the data pipeline to read the file.")
