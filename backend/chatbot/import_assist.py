"""AI-assisted import of benchmark and greenfield-focus data in any format (rule A23, validated 2026-12-22).

The team receives benchmark extracts and public statistics (employment by region, labour availability, energy
prices, logistics rates...) in formats that are not our templates. This module turns such a file into rows of
the benchmark workbook (`backend/location/benchmarks.py`) or values of a greenfield focus study
(`backend/location/greenfield_focus.py`):

1. `preview_file` (shared with mapping_assist) finds the header row of each sheet and keeps a few truncated
   sample rows — that, the target schema and the unit allow-list are what is sent to the LLM;
2. the LLM proposes a MAPPING only: source sheet / column → target table / field (or criterion id), a unit
   conversion of the allow-list of `config/ai_assistant.yaml` (import.units), the key used to join the rows
   (country, region, location, candidate...), unmapped columns with reasons, questions;
3. `validate_mapping` checks it against the target schema and the REAL headers, and checks that the keys resolve
   on the full file (one retry, then an error — assist_common.ask);
4. `build_preview` reads EVERY row of the file with our code, resolves the keys with our code (country names /
   ISO codes, regions, candidate names), parses and converts the numbers with our code: the LLM never supplies a
   value. Each cell is `new_row`, `fill` (empty today), `same`, `conflict` (a different value exists) or
   `currency_mismatch` (never written);
5. `accept_*` (the consultant's explicit act, author required) writes new rows / empty cells, and the conflicts
   the consultant ticked, with `source` = "<file> (AI-assisted import, accepted by <author> <date>)"; the benchmark
   workbook is backed up first. The accepted mapping can be saved as a recipe (config/import_recipes/<name>.yaml)
   and re-applied without the LLM when a file with the same headers comes back.
"""
from __future__ import annotations

import csv
import io
import json
import math
import re
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any

import yaml
from openpyxl import load_workbook

from backend.ingestion import normalize as nz
from backend.location import benchmarks as bm

from .assist_common import NOTE, ask, confidence, text_list
from .config import LLMSettings
from .mapping_assist import preview_file
from .translator import ProposalError

TARGETS = ("benchmarks", "greenfield_focus")
GF_TABLE = "values"
GF_KEYS = ("candidate", "region", "country")
CONST_KEYS = {"flow_type": bm.FLOW_TYPES, "archetype": bm.ARCHETYPES}
META = {"benchmarks": ("currency", "year", "comment"), "greenfield_focus": ("comment",)}
_SLUG = re.compile(r"[^a-z0-9]+")


def slug(s: str, n: int = 40) -> str:
    return _SLUG.sub("_", str(s).lower()).strip("_")[:n] or "recipe"


def units(cfg: dict) -> dict[str, dict]:
    return {str(k): dict(factor=float(v.get("factor", 1)), description=str(v.get("description", "")))
            for k, v in (cfg.get("units") or {"none": {"factor": 1}}).items()}


# --------------------------------------------------------------------------- #
# Target context (what can be written, how keys resolve)
# --------------------------------------------------------------------------- #
class Target:
    """Schema + key resolution of one target. `bench_raw` = the benchmark workbook as it is on disk (raw values,
    before EUR conversion) or None; `study` / `crits` for a greenfield focus study."""

    def __init__(self, kind: str, countries, aliases: dict | None = None, bench_raw: dict | None = None,
                 study: dict | None = None, crits: list | None = None):
        if kind not in TARGETS:
            raise ProposalError(f"target must be one of {', '.join(TARGETS)}")
        self.kind = kind
        self.countries = countries
        self.cr = nz.CountryResolver(countries, aliases)
        self.regions = {nz.norm_text(r): r for r in set(countries.region)}
        self.bench_raw = bench_raw or {}
        self.study = study or {}
        self.crits = {c.id: c for c in (crits or [])}
        locs = self.bench_raw.get("locations", {}).get("rows", [])
        self.location_ids = {str(r.get("location_id")) for r in locs if r.get("location_id")}
        self.fx = {str(r.get("currency")).strip() for r in locs if r.get("currency") and r.get("fx_to_eur")} | {"EUR"}

    # ---- schema
    def tables(self) -> list[str]:
        return list(bm.TABLES) if self.kind == "benchmarks" else [GF_TABLE]

    def key_fields(self, table: str) -> tuple[str, ...]:
        return bm.TABLES[table].key if self.kind == "benchmarks" else ()

    def value_fields(self, table: str) -> dict[str, Any]:
        if self.kind == "greenfield_focus":
            return dict(self.crits)
        spec = bm.TABLES[table]
        return {f.name: f for f in spec.fields if f.name not in spec.key}

    def is_money(self, table: str, field: str) -> bool:
        if self.kind != "benchmarks":
            return False
        f = self.value_fields(table).get(field)
        return bool(f and f.money and field not in bm.NOT_CONVERTED)

    def is_text(self, table: str, field: str) -> bool:
        f = self.value_fields(table).get(field)
        return self.kind == "benchmarks" and f is not None and f.dtype == "str"

    # ---- key resolution (our code, never the LLM)
    def resolve(self, table: str, kfield: str, v) -> list[str] | None:
        """Resolved key value(s): one for a benchmark key, the matching candidate ids for a greenfield key."""
        if nz.is_missing(v):
            return None
        if self.kind == "greenfield_focus":
            cands = self.study.get("candidates", [])
            if kfield == "candidate":
                t = nz.norm_text(v)
                hits = [c["candidate_id"] for c in cands if t in (nz.norm_text(c["candidate_id"]), nz.norm_text(c["name"]))]
            elif kfield == "region":
                t = nz.norm_text(v)
                hits = [c["candidate_id"] for c in cands if c.get("region") and nz.norm_text(c["region"]) == t]
            else:
                iso = self.cr.resolve(v)
                hits = [c["candidate_id"] for c in cands if iso and c["country"] == iso]
            return hits or None
        if kfield == "country":
            iso = self.cr.resolve(v)
            return [iso] if iso else None
        if kfield == "region":
            r = self.regions.get(nz.norm_text(v))
            return [r] if r else None
        if kfield in CONST_KEYS:
            s = str(v).strip().lower()
            return [s] if s in CONST_KEYS[kfield] else None
        if kfield == "location_id":
            s = str(v).strip()
            return [s] if (table == "locations" or s in self.location_ids) and s else None
        return [str(v).strip()]

    # ---- prompt text
    def schema_text(self, unit_list: dict[str, dict]) -> str:
        out = []
        if self.kind == "benchmarks":
            out.append("Target: the generic benchmark database (one table per topic, values by country / region).")
            for name, spec in bm.TABLES.items():
                keys = ", ".join(spec.key)
                fields = "; ".join(f"{f.name} ({f.dtype}{', money' if f.money and f.name not in bm.NOT_CONVERTED else ''}"
                                   f"): {f.description}" for f in spec.fields if f.name not in spec.key)
                out.append(f"- table {name} — {spec.description}. Key: {keys}. Fields: {fields}")
            out.append("Key fields: country = a country name or code (resolved by the tool to ISO2); region = one of "
                       f"{', '.join(sorted(self.regions.values()))}; flow_type = bulk | finished (may be a constant); "
                       "archetype = distillery | bottling | dc (may be a constant); labour.location_id may be "
                       "omitted (whole country).")
            out.append("Meta (optional): currency = column holding an ISO 4217 code, or a constant read from a "
                       f"header such as 'Cost (USD)' (currencies with a rate today: {', '.join(sorted(self.fx))}) — "
                       "REQUIRED when a money field is mapped; year = column or constant; comment = column.")
        else:
            out.append(f"Target: the criteria values of a greenfield focus study (region {self.study.get('region')}).")
            out.append("Use table 'values'; each mapped column goes to ONE criterion id:")
            for c in self.crits.values():
                out.append(f"- {c.id}: {c.label} — unit: {c.unit}; {c.direction.replace('_', ' ')}; {c.definition}")
            out.append("Candidates of the study (key = candidate: a column with their name; region: a column with "
                       "their region / zone, the value applies to every candidate of that region; country: a column "
                       "with a country, applies to every candidate of that country):")
            for c in self.study.get("candidates", []):
                out.append(f"- {c['candidate_id']}: {c['name']} ({c['country']}, region {c.get('region') or '-'})")
            out.append("Meta (optional): comment = column.")
        out.append("Unit conversions allowed (value in the file × factor): "
                   + "; ".join(f"{k} (×{v['factor']:g}: {v['description']})" for k, v in unit_list.items()))
        return "\n".join(out)


# --------------------------------------------------------------------------- #
# Reading the file (full rows, our code)
# --------------------------------------------------------------------------- #
def read_rows(path: Path, pv: dict, sheet: str, header_row: int) -> list[tuple[int, dict]]:
    """(1-based row number in the file, {header: value}) for every data row below the header row."""
    if pv["kind"] == "csv":
        c = pv["csv"]
        text = path.read_bytes().decode(c["encoding"], errors="replace")
        rows: list[tuple] = [tuple(r) for r in csv.reader(io.StringIO(text), delimiter=c["sep"])]
    else:
        wb = load_workbook(path, read_only=True, data_only=True)
        try:
            rows = [tuple(r) for r in wb[sheet].iter_rows(values_only=True)]
        finally:
            wb.close()
    if len(rows) <= header_row:
        return []
    head = [str(h).strip() if h is not None else "" for h in rows[header_row]]
    out = []
    for i, r in enumerate(rows[header_row + 1:], start=header_row + 2):
        rec = {h: (r[j] if j < len(r) else None) for j, h in enumerate(head) if h}
        if any(not nz.is_missing(v) for v in rec.values()):
            out.append((i, rec))
    return out


def number(v) -> float | None:
    x = nz.to_float(v)
    return None if x is None or math.isnan(x) or math.isinf(x) else x


# --------------------------------------------------------------------------- #
# Validation of a mapping (LLM answer, edited mapping or recipe)
# --------------------------------------------------------------------------- #
def _col(v, headers: list[str], where: str, errors: list[str]) -> str | None:
    if not isinstance(v, str) or not v.strip():
        errors.append(f"{where}: must be a column name")
        return None
    if v in headers:
        return v
    near = {h.strip().lower(): h for h in headers}
    if v.strip().lower() in near:
        return near[v.strip().lower()]
    errors.append(f"{where}: column '{v}' not in the sheet (headers: {', '.join(headers[:25])})")
    return None


def validate_mapping(obj: dict, pv: dict, path: Path, tg: Target, unit_list: dict) -> tuple[list[dict], list[str]]:
    """Canonical entries [{sheet, header_row, table, keys, columns, meta, ...}] and the errors."""
    errors: list[str] = []
    entries = obj.get("sheets")
    if not isinstance(entries, list) or not entries:
        return [], [] if obj.get("skipped_sheets") else ["`sheets` must be a non-empty list (or explain in "
                                                          "skipped_sheets why nothing maps)"]
    by_name = {s["name"]: s for s in pv["sheets"] if not s.get("empty")}
    out = []
    for n, e in enumerate(entries, 1):
        if not isinstance(e, dict):
            errors.append(f"entry {n}: must be an object")
            continue
        sheet = "csv" if pv["kind"] == "csv" else e.get("sheet")
        if sheet not in by_name:
            errors.append(f"entry {n}: sheet '{e.get('sheet')}' not in the file (sheets: {', '.join(by_name)})")
            continue
        sv = by_name[sheet]
        headers = sv["headers"]
        table = e.get("table") if tg.kind == "benchmarks" else GF_TABLE
        if table not in tg.tables():
            errors.append(f"entry {n}: unknown table '{e.get('table')}' (tables: {', '.join(tg.tables())})")
            continue
        where = f"entry {n} ({sheet} → {table})"
        # keys
        keys_in: dict = e["keys"] if isinstance(e.get("keys"), dict) else {}
        keys: dict[str, dict] = {}
        allowed_keys = tg.key_fields(table) if tg.kind == "benchmarks" else GF_KEYS
        for k, rule in keys_in.items():
            if k not in allowed_keys:
                errors.append(f"{where}: '{k}' is not a key of {table} (keys: {', '.join(allowed_keys)})")
                continue
            if not isinstance(rule, dict):
                errors.append(f"{where}: key {k} must be {{column}} or {{const}}")
                continue
            if rule.get("column") is not None:
                c = _col(rule["column"], headers, f"{where}.keys.{k}", errors)
                if c:
                    keys[k] = dict(column=c)
            elif rule.get("const") is not None and k in CONST_KEYS:
                if str(rule["const"]).lower() not in CONST_KEYS[k]:
                    errors.append(f"{where}: key {k} constant must be one of {', '.join(CONST_KEYS[k])}")
                else:
                    keys[k] = dict(const=str(rule["const"]).lower())
            else:
                errors.append(f"{where}: key {k} needs a column" + (" or a constant" if k in CONST_KEYS else ""))
        if tg.kind == "benchmarks":
            need = [k for k in tg.key_fields(table) if not (table == "labour" and k == "location_id")]
            miss = [k for k in need if k not in keys]
            if miss:
                errors.append(f"{where}: key field(s) not mapped: {', '.join(miss)}")
        elif len(keys) != 1:
            errors.append(f"{where}: map exactly one key: candidate, region or country")
        # columns
        cols_in: list = e["columns"] if isinstance(e.get("columns"), list) else []
        if not cols_in:
            errors.append(f"{where}: `columns` must be a non-empty list of {{column, field, unit}}")
        fields = tg.value_fields(table)
        cols: list[dict] = []
        seen: set[str] = set()
        for m in cols_in:
            if not isinstance(m, dict):
                errors.append(f"{where}: each column mapping must be an object")
                continue
            c = _col(m.get("column"), headers, f"{where}.columns", errors)
            f, u = m.get("field"), m.get("unit") or "none"
            if f not in fields:
                errors.append(f"{where}: '{f}' is not a field of {table} (fields: {', '.join(fields)})")
                continue
            if f in seen:
                errors.append(f"{where}: field '{f}' mapped twice")
                continue
            if u not in unit_list:
                errors.append(f"{where}: unit '{u}' of {f} not in the allow-list ({', '.join(unit_list)})")
                continue
            if tg.is_text(table, f) and u != "none":
                errors.append(f"{where}: {f} is a text field: unit must be none")
                continue
            if c:
                seen.add(f)
                cols.append(dict(column=c, field=f, unit=u))
        # meta
        meta_in: dict = e["meta"] if isinstance(e.get("meta"), dict) else {}
        meta: dict[str, dict] = {}
        for k, rule in meta_in.items():
            if rule in (None, {}, ""):
                continue
            if k not in META[tg.kind] or not isinstance(rule, dict):
                errors.append(f"{where}: meta '{k}' not allowed (allowed: {', '.join(META[tg.kind])})")
                continue
            if rule.get("column") is not None:
                c = _col(rule["column"], headers, f"{where}.meta.{k}", errors)
                if c:
                    meta[k] = dict(column=c)
            elif rule.get("const") is not None and k in ("currency", "year"):
                v = str(rule["const"]).strip().upper() if k == "currency" else rule["const"]
                if k == "currency" and v not in tg.fx:
                    errors.append(f"{where}: currency {v} has no fx_to_eur in the locations sheet "
                                  f"(available: {', '.join(sorted(tg.fx))})")
                elif k == "year" and not (isinstance(v, (int, float)) and 1990 <= float(v) <= 2100):
                    errors.append(f"{where}: year constant must be a year")
                else:
                    meta[k] = dict(const=v if k == "currency" else int(v))
            else:
                errors.append(f"{where}: meta {k} needs a column" + (" or a constant" if k in ("currency", "year") else ""))
        if table != "locations" and any(tg.is_money(table, c["field"]) for c in cols) and "currency" not in meta:
            errors.append(f"{where}: money field(s) mapped without a currency: map the currency column, or give the "
                          "currency as a constant if the header states it")
        header_row = int(sv["header_row"])
        entry: dict[str, Any] = dict(sheet=sheet, header_row=header_row, table=table, keys=keys, columns=cols,
                                     meta=meta)
        # keys must resolve on the full file
        if cols and keys and not [x for x in errors if x.startswith(where)]:
            rows = read_rows(path, pv, str(sheet), header_row)
            ok, bad = _resolve_count(entry, rows, tg)
            if rows and ok == 0:
                errors.append(f"{where}: no row of the sheet resolves its key (e.g. {', '.join(bad[:5])}) — check "
                              "the key column")
        why = {str(u.get("column")): str(u.get("reason") or "") for u in e.get("unmapped_columns") or []
               if isinstance(u, dict)}
        used = {c["column"] for c in cols} | {r["column"] for r in keys.values() if "column" in r} | \
            {r["column"] for r in meta.values() if "column" in r}
        entry["_meta"] = dict(confidence=confidence(e.get("confidence")), notes=str(e.get("notes") or ""),
                              unmapped_columns=[dict(column=h, reason=why.get(h, "not used by the mapping"))
                                                for h in headers if h not in used])
        out.append(entry)
    return out, errors


def _key_values(entry: dict, rec: dict, tg: Target) -> tuple[dict[str, list[str]] | None, str]:
    """Resolved key values of one row (None if unresolved) and the raw label (for messages)."""
    res: dict[str, list[str]] = {}
    raw = []
    for k, rule in entry["keys"].items():
        v = rule["const"] if "const" in rule else rec.get(rule["column"])
        raw.append(str(v) if v is not None else "")
        r = tg.resolve(entry["table"], k, v)
        if r is None:
            return None, " | ".join(raw)
        res[k] = r
    return res, " | ".join(raw)


def _resolve_count(entry: dict, rows: list[tuple[int, dict]], tg: Target) -> tuple[int, list[str]]:
    ok, bad = 0, []
    for _, rec in rows:
        r, raw = _key_values(entry, rec, tg)
        if r is None:
            bad.append(f"'{raw}'")
        else:
            ok += 1
    return ok, bad


def strip_meta(entries: list[dict]) -> list[dict]:
    return [{k: v for k, v in e.items() if k != "_meta"} for e in entries]


# --------------------------------------------------------------------------- #
# Preview (values read and converted by our code)
# --------------------------------------------------------------------------- #
def _same(a, b) -> bool:
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return math.isclose(float(a), float(b), rel_tol=1e-9, abs_tol=1e-12)
    return str(a).strip() == str(b).strip()


def build_preview(path: Path, pv: dict, entries: list[dict], tg: Target, unit_list: dict) -> dict:
    """Cells that an Accept would write, with their status against what exists today."""
    cells: dict[str, dict] = {}
    unresolved: list[dict] = []
    findings: list[dict] = []
    for e in entries:
        rows = read_rows(path, pv, e["sheet"], e["header_row"])
        for rownum, rec in rows:
            keys, raw = _key_values(e, rec, tg)
            if keys is None:
                unresolved.append(dict(sheet=e["sheet"], row=rownum, key=raw, table=e["table"]))
                continue
            cur = None
            meta = {k: (r["const"] if "const" in r else rec.get(r["column"])) for k, r in e["meta"].items()}
            currency = str(meta["currency"]).strip().upper() if not nz.is_missing(meta.get("currency")) else None
            for m in e["columns"]:
                rawv = rec.get(m["column"])
                if nz.is_missing(rawv):
                    continue
                if tg.kind == "benchmarks" and tg.is_text(e["table"], m["field"]):
                    value: Any = str(rawv).strip()
                else:
                    x = number(rawv)
                    if x is None:
                        findings.append(dict(severity="warning", sheet=e["sheet"], row=rownum, column=m["column"],
                                             message=f"'{rawv}' is not a number: not imported"))
                        continue
                    value = round(x * unit_list[m["unit"]]["factor"], 10)
                targets = _targets(e, keys, m["field"], tg)
                for tkey, kd in targets:
                    cid = f"{e['table']}|{tkey}|{m['field']}"
                    if cid in cells:
                        if not _same(cells[cid]["value"], value):
                            findings.append(dict(severity="warning", sheet=e["sheet"], row=rownum, column=m["column"],
                                                 message=f"{cid}: a second value {value:g} in the file — the first one "
                                                 f"({cells[cid]['value']:g}, row {cells[cid]['row']}) is kept"
                                                 if isinstance(value, float) else f"{cid}: second value ignored"))
                        continue
                    cur, cur_currency, exists = _current(tg, e["table"], kd, m["field"])
                    if not exists:
                        status = "new_row"
                    elif cur is None or nz.is_missing(cur):
                        status = "fill"
                    elif _same(cur, value):
                        status = "same"
                    else:
                        status = "conflict"
                    if (tg.kind == "benchmarks" and exists and tg.is_money(e["table"], m["field"]) and currency
                            and cur_currency and currency != cur_currency and status != "same"):
                        status = "currency_mismatch"
                    cells[cid] = dict(id=cid, table=e["table"], key=tkey, keys=kd, field=m["field"], value=value,
                                      source_value=str(rawv)[:40], unit=m["unit"], current=cur, status=status,
                                      currency=currency, sheet=e["sheet"], row=rownum,
                                      year=meta.get("year"), comment=meta.get("comment"))
                    if tg.kind == "greenfield_focus":
                        cells[cid]["name"] = next((c["name"] for c in tg.study.get("candidates", [])
                                                   if c["candidate_id"] == tkey), tkey)
    out = sorted(cells.values(), key=lambda c: (c["table"], c["key"], c["field"]))
    counts = {s: sum(1 for c in out if c["status"] == s)
              for s in ("new_row", "fill", "same", "conflict", "currency_mismatch")}
    return dict(cells=out, counts=counts, unresolved=unresolved, findings=findings)


def _targets(e: dict, keys: dict[str, list[str]], field: str, tg: Target) -> list[tuple[str, dict]]:
    if tg.kind == "greenfield_focus":
        (ids,) = keys.values()
        return [(cid, dict(candidate_id=cid, criterion_id=field)) for cid in ids]
    kd = {k: v[0] for k, v in keys.items()}
    spec = bm.TABLES[e["table"]]
    full = {k: kd.get(k, "") for k in spec.key}
    return [("|".join(full[k] for k in spec.key), full)]


def _current(tg: Target, table: str, kd: dict, field: str) -> tuple[Any, str | None, bool]:
    """(current value, current row currency, row exists)."""
    if tg.kind == "greenfield_focus":
        for v in tg.study.get("_values", []):
            if v["candidate_id"] == kd["candidate_id"] and v["criterion_id"] == kd["criterion_id"]:
                return v["value"], None, True
        return None, None, True          # a candidate always exists: an empty value is a fill
    t = tg.bench_raw.get(table)
    if not t:
        return None, None, False
    spec = bm.TABLES[table]
    for r in t["rows"]:
        if all(str(r.get(k) or "").strip() == str(kd.get(k) or "") for k in spec.key):
            cur = str(r.get("currency")).strip().upper() if r.get("currency") else None
            return r.get(field), cur, True
    return None, None, False


# --------------------------------------------------------------------------- #
# Benchmark workbook (raw, as on disk)
# --------------------------------------------------------------------------- #
def read_bench_raw(path: Path) -> dict:
    """{table: {header: [...], rows: [{col: value, _row: n}]}} — values as typed (row currency), EXAMPLE rows out."""
    if not path.exists():
        return {}
    wb = load_workbook(path, read_only=True, data_only=True)
    out: dict[str, dict] = {}
    try:
        for name in bm.TABLES:
            if name not in wb.sheetnames:
                continue
            rows = list(wb[name].iter_rows(values_only=True))
            if not rows:
                continue
            head = [str(h).strip() if h is not None else "" for h in rows[0]]
            start = 1
            if len(rows) > 1 and {str(v).lower() for v in rows[1] if v is not None} <= {"required", "optional"}:
                start = 3
            recs = []
            for i, r in enumerate(rows[start:], start=start + 1):
                rec = {h: r[j] if j < len(r) else None for j, h in enumerate(head) if h}
                if all(nz.is_missing(v) for v in rec.values()):
                    continue
                if str(rec.get("source") or "").upper().startswith(bm.EXAMPLE_TAG):
                    continue
                recs.append(rec | {"_row": i})
            out[name] = dict(header=head, rows=recs)
    finally:
        wb.close()
    return out


def backup(path: Path) -> Path | None:
    if not path.exists():
        return None
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    dst = path.with_name(f"{path.stem}_{ts}{path.suffix}")
    k = 2
    while dst.exists():
        dst = path.with_name(f"{path.stem}_{ts}_{k}{path.suffix}")
        k += 1
    shutil.copy2(path, dst)
    return dst


def source_tag(file: str, author: str) -> str:
    return f"{file} (AI-assisted import, accepted by {author.strip()} {datetime.now().date().isoformat()})"


def merge_benchmarks(path: Path, cells: list[dict], tag: str, conf_level: str) -> dict:
    """Writes the cells into the workbook (creating it from the template if absent). Returns counts."""
    if not path.exists():
        bm.write_workbook(path, with_example=False)
    wb = load_workbook(path)
    added_rows, written = 0, 0
    by_table: dict[str, list[dict]] = {}
    for c in cells:
        by_table.setdefault(c["table"], []).append(c)
    for table, cs in by_table.items():
        spec = bm.TABLES[table]
        if table not in wb.sheetnames:
            ws = wb.create_sheet(table)
            for j, col in enumerate(spec.columns, start=1):
                ws.cell(1, j, col)
        ws = wb[table]
        head = {str(ws.cell(1, j).value).strip(): j for j in range(1, ws.max_column + 1) if ws.cell(1, j).value}
        for col in spec.columns:                    # older workbooks: add a missing column (backward compatible)
            if col not in head:
                j = ws.max_column + 1
                ws.cell(1, j, col)
                head[col] = j
        template_rows = str(ws.cell(2, 1).value or "").lower() in ("required", "optional")
        first = 4 if template_rows else 2
        index: dict[str, int] = {}
        for i in range(first, ws.max_row + 1):
            if str(ws.cell(i, head["source"]).value or "").upper().startswith(bm.EXAMPLE_TAG):
                continue
            k = "|".join(str(ws.cell(i, head[f]).value or "").strip() for f in spec.key)
            if k.strip("|"):
                index.setdefault(k, i)
        touched: dict[int, set[str]] = {}
        for c in cs:
            hit = index.get(c["key"])
            if hit is None:
                i = max(ws.max_row + 1, first)
                index[c["key"]] = i
                for f, v in c["keys"].items():
                    if v:
                        ws.cell(i, head[f], v)
                ws.cell(i, head["source"], tag)
                ws.cell(i, head["confidence"], conf_level)
                if c.get("currency"):
                    ws.cell(i, head["currency"], c["currency"])
                if not nz.is_missing(c.get("year")):
                    y = number(c["year"])
                    ws.cell(i, head["year"], int(y) if y else c["year"])
                if c.get("comment"):
                    ws.cell(i, head["comment"], str(c["comment"]))
                added_rows += 1
                touched[i] = set()
            elif hit not in touched:
                i = hit
                touched[i] = set()
                if c.get("currency") and not ws.cell(i, head["currency"]).value:
                    ws.cell(i, head["currency"], c["currency"])
            else:
                i = hit
            ws.cell(i, head[c["field"]], c["value"])
            touched[i].add(c["field"])
            written += 1
        for i, fields in touched.items():
            src = str(ws.cell(i, head["source"]).value or "")
            if fields and tag not in src:
                ws.cell(i, head["source"], f"{src} | {tag}" if src else tag)
                com = str(ws.cell(i, head["comment"]).value or "")
                note = f"{', '.join(sorted(fields))} from AI-assisted import"
                ws.cell(i, head["comment"], f"{com}; {note}" if com else note)
    wb.save(path)
    return dict(rows_added=added_rows, cells_written=written)


# --------------------------------------------------------------------------- #
# LLM proposal
# --------------------------------------------------------------------------- #
def build_system_prompt(tg: Target, unit_list: dict) -> str:
    return "\n".join([
        "You map the columns of a data file (benchmark extract, public statistics) to a target schema. You only "
        "PROPOSE a mapping: the tool reads and converts every value itself, and a consultant reviews and accepts.",
        "", tg.schema_text(unit_list), "",
        "Rules: use ONLY column headers of the file, spelled exactly. Choose the unit conversion from the allowed list "
        "only (from the header or the sample values, e.g. 'kEUR', '%', 'per month'); if the unit cannot be told, "
        "leave the column unmapped and ask in questions. Never give a value or a factor of your own. Names (countries, "
        "regions, candidates) are resolved by the tool: just name the key column. A sheet that matches nothing goes "
        "in skipped_sheets with a reason. One sheet may feed several tables (one entry per table).",
        "", "Answer with ONE JSON object only, no prose, no code fence:",
        '{"sheets": [{"sheet": "...", "table": "...", "keys": {"<key field>": {"column": "..."} or {"const": "..."}}, '
        '"columns": [{"column": "...", "field": "...", "unit": "<allowed unit id>"}], '
        '"meta": {"currency": {"column": "..."} or {"const": "USD"}, "year": {"column": "..."} or {"const": 2025}, '
        '"comment": {"column": "..."}}, "confidence": 0-1, '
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


def view_cfg(cfg: dict) -> dict:
    return {k: cfg[k] for k in ("sample_rows", "max_cell_chars", "max_sheets", "max_columns", "header_scan_rows")
            if k in cfg}


def suggest(path: Path, tg: Target, settings: LLMSettings, cfg: dict) -> dict:
    pv = preview_file(path, view_cfg(cfg))
    if not any(not s.get("empty") for s in pv["sheets"]):
        raise ProposalError("the file has no readable header row")
    ul = units(cfg)

    def check(obj):
        return validate_mapping(obj, pv, path, tg, ul)

    entries, obj, attempts = ask(settings, build_system_prompt(tg, ul), build_user_message(pv), check,
                                 "import mapping", max_tokens=3000)
    plain = strip_meta(entries)
    return dict(file=pv["file"], target=tg.kind, mapping=plain, details=[e["_meta"] for e in entries],
                preview=build_preview(path, pv, plain, tg, ul),
                skipped_sheets=[dict(sheet=str(x.get("sheet")), reason=str(x.get("reason") or ""))
                                for x in obj.get("skipped_sheets") or [] if isinstance(x, dict)],
                questions=text_list(obj.get("questions")), attempts=attempts, model=settings.model,
                sent=dict(sheets=[s["name"] for s in pv["sheets"]], sample_rows=cfg.get("sample_rows", 5),
                          max_cell_chars=cfg.get("max_cell_chars", 40)),
                note=NOTE + " Every value of the preview is read from the file and converted by the tool.")


def check_mapping(path: Path, tg: Target, mapping: list[dict], cfg: dict) -> tuple[dict, list[dict]]:
    """Re-validates an (edited) mapping or a recipe against the file; (file view, canonical entries)."""
    pv = preview_file(path, view_cfg(cfg))
    entries, errors = validate_mapping(dict(sheets=mapping), pv, path, tg, units(cfg))
    if errors:
        raise ProposalError("the mapping does not fit this file", errors)
    if not entries:
        raise ProposalError("nothing to import")
    return pv, strip_meta(entries)


# --------------------------------------------------------------------------- #
# Recipes
# --------------------------------------------------------------------------- #
def recipe_path(rdir: Path, name: str) -> Path:
    return Path(rdir) / f"{slug(name)}.yaml"


def save_recipe(rdir: Path, name: str, target: str, mapping: list[dict], author: str, file: str, model: str = "") -> Path:
    rdir = Path(rdir)
    rdir.mkdir(parents=True, exist_ok=True)
    p = recipe_path(rdir, name)
    body = dict(name=name.strip(), target=target, created_by=author.strip(), created_at=datetime.now().isoformat(timespec="seconds"),
                first_file=file, model=model or None, mapping=[{k: v for k, v in e.items() if k != "header_row"}
                                                               for e in mapping])
    header = (f"# Import recipe (rule A23, validated 2026-12-22): {target}. Mapping proposed by the AI assistant and accepted by "
              f"{author.strip()} on {datetime.now().date().isoformat()}.\n# Re-applied without the assistant to files "
              "with the same sheets and headers. Values are always read and converted by the tool.\n")
    p.write_text(header + yaml.safe_dump(body, sort_keys=False, allow_unicode=True, width=120), encoding="utf-8")
    return p


def list_recipes(rdir: Path, target: str | None = None) -> list[dict]:
    rdir = Path(rdir)
    if not rdir.exists():
        return []
    out = []
    for p in sorted(rdir.glob("*.yaml")):
        try:
            r = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
        except yaml.YAMLError:
            continue
        if target and r.get("target") != target:
            continue
        out.append(dict(id=p.stem, name=r.get("name", p.stem), target=r.get("target"), created_by=r.get("created_by"),
                        created_at=r.get("created_at"), first_file=r.get("first_file"), mapping=r.get("mapping") or []))
    return out


def recipe_fits(recipe: dict, pv: dict) -> bool:
    """Every sheet and column the recipe uses is in the file."""
    sheets = {("csv" if pv["kind"] == "csv" else s["name"]): set(s["headers"]) for s in pv["sheets"] if not s.get("empty")}
    for e in recipe.get("mapping") or []:
        sh = "csv" if pv["kind"] == "csv" else e.get("sheet")
        if sh not in sheets:
            return False
        cols = {m.get("column") for m in e.get("columns") or []} | \
            {r.get("column") for r in (e.get("keys") or {}).values() if isinstance(r, dict) and r.get("column")} | \
            {r.get("column") for r in (e.get("meta") or {}).values() if isinstance(r, dict) and r.get("column")}
        if not cols <= sheets[sh]:
            return False
    return bool(recipe.get("mapping"))

