"""Ingestion engine: raw files + template → traceable consolidated tables.

Steps, table by table (in `TABLE_ORDER`):
1. extract each source declared in `config/mapping.yaml` (read, drop total rows,
   drop exact duplicates, normalise column by column);
2. aggregate transactional tables (demand, volumes);
3. merge field by field following the source priority, logging every conflict;
4. complete with the assumptions of `config/assumptions.yaml` (always traced).

Outputs: consolidated tables + `lineage` (origin of every value) + `conflicts` + `issues`.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd
import yaml

from backend.model.schemas import TABLE_ORDER, TABLES, TableSpec
from backend.paths import data_path

from . import corrections as corr
from . import normalize as nz

ROOT = Path(__file__).resolve().parents[2]
REL_TOL = 0.005  # relative gap above which two numeric values are "in conflict"


@dataclass
class Issue:
    kind: str
    message: str
    source_id: str = ""
    ref: str = ""
    table: str = ""
    key: str = ""
    value: str = ""


@dataclass
class IngestionResult:
    tables: dict[str, pd.DataFrame]
    lineage: pd.DataFrame
    conflicts: pd.DataFrame
    issues: pd.DataFrame
    sources: pd.DataFrame


@dataclass
class _Ctx:
    root: Path
    mapping: dict
    assumptions: dict
    aliases: dict
    tables: dict[str, pd.DataFrame] = field(default_factory=dict)
    issues: list[Issue] = field(default_factory=list)
    site_records: list[dict] = field(default_factory=list)
    site_resolver: nz.SiteResolver | None = None
    country_resolver: nz.CountryResolver | None = None
    source_log: list[dict] = field(default_factory=list)
    corrections: pd.DataFrame | None = None
    corrections_path: Path | None = None

    def issue(self, **kw):
        self.issues.append(Issue(**{k: ("" if v is None else str(v)) for k, v in kw.items()}))


# --------------------------------------------------------------------------- #
# Reading
# --------------------------------------------------------------------------- #
def _path(ctx: _Ctx, template: str) -> Path:
    p = ctx.mapping.get("paths", {})
    return data_path(template.format(raw=p.get("raw", "data/raw"), template=p.get("template", "")), ctx.root)


def _read(ctx: _Ctx, src: dict) -> list[tuple[str, pd.DataFrame, int]]:
    """Returns [(sheet_name, dataframe, excel_row_of_first_record)]."""
    path = _path(ctx, src["file"])
    if not path.exists():
        ctx.issue(kind="file_missing", message=f"File not found: {path.name}", source_id=src["id"])
        return []
    if "csv" in src:
        c = src["csv"]
        df = pd.read_csv(path, sep=c.get("sep", ","), encoding=c.get("encoding", "utf-8"), dtype=str,
                         keep_default_na=False, na_values=[""])  # "NA" = Namibia, not "missing"
        return [("csv", df, 2)]
    header = int(src.get("header_row", 0))
    sheet = src.get("sheet", 0)
    try:
        frames = pd.read_excel(path, sheet_name=None if sheet == "*" else sheet, header=header, dtype=object,
                               keep_default_na=False, na_values=[""])
    except ValueError as e:  # sheet not found
        ctx.issue(kind="sheet_missing", message=str(e), source_id=src["id"])
        return []
    if not isinstance(frames, dict):
        frames = {sheet: frames}
    return [(name, df, header + 2) for name, df in frames.items()]


# --------------------------------------------------------------------------- #
# Normalising one value according to the column rule
# --------------------------------------------------------------------------- #
def _parse(v, kind: str):
    if nz.is_missing(v):
        return None
    if kind == "float":
        return nz.to_float(v)
    if kind == "int":
        f = nz.to_float(v)
        return None if f is None else int(round(f))
    if kind == "bool":
        s = nz.norm_text(v)
        return True if s in {"true", "1", "yes", "y"} else False if s in {"false", "0", "no", "n"} else None
    if kind == "liters":
        return nz.liters(v)
    s = str(v).strip()
    return s[:-2] if re.fullmatch(r"-?\d+\.0", s) else s


parse_value = _parse   # public name: the dashboard checks a manual correction with the engine's own parsing


def _lpb(ctx: _Ctx, product_id: str | None) -> tuple[float, bool]:
    prods = ctx.tables.get("products")
    if prods is not None and product_id is not None:
        s = prods.set_index("product_id").liters_per_bottle
        v = s.get(product_id)
        if v is not None and not pd.isna(v):
            return float(v), False
    return float(ctx.assumptions.get("default_liters_per_bottle", 0.75)), True


def _record_from_row(ctx: _Ctx, src: dict, spec: TableSpec, row: pd.Series, sheet: str, ref: str) -> dict | None:
    rec: dict = {"_ref": ref}
    cols = src["columns"]
    vocab = nz.vocabulary()
    if cols == "identity":
        for f, dtype in spec.fields.items():
            if f in row.index:
                rec[f] = _parse(row[f], dtype)
        return rec if all(not nz.is_missing(rec.get(k)) for k in spec.key) else None

    # simple fields first (unit conversion may depend on product_id)
    order = sorted(cols.items(), key=lambda kv: ("convert" in kv[1] or "line_label" in kv[1]))
    for f, rule in order:
        raw = row.get(rule["from"]) if "from" in rule else None
        val = None
        if "const" in rule:
            val = rule["const"]
        elif "resolve" in rule:
            how = rule["resolve"]
            if how == "site":
                val = ctx.site_resolver.resolve(raw, rule.get("site_type")) if ctx.site_resolver else None
                if val is None and not nz.is_missing(raw):
                    ctx.issue(kind="site_unresolved",
                              message=f"Site label not recognised ({rule.get('site_type', '')}) — "
                                      f"add it to config/site_aliases.csv",
                              source_id=src["id"], ref=ref, table=spec.name, value=raw)
            elif how == "product":
                val = nz.product_code(raw)
                if val is None and not nz.is_missing(raw):
                    ctx.issue(kind="product_unresolved", message="Unreadable item code",
                              source_id=src["id"], ref=ref, table=spec.name, value=raw)
            elif how == "market":
                assert ctx.country_resolver is not None   # set by run() before any source is read
                iso = ctx.country_resolver.resolve(raw)
                val = f"MKT_{iso}" if iso else None
                if val is None and not nz.is_missing(raw):
                    ctx.issue(kind="country_unresolved", message="Country not in the country master",
                              source_id=src["id"], ref=ref, table=spec.name, value=raw)
            elif how.startswith("vocab:"):
                kind = how.split(":", 1)[1]
                val = nz.from_vocab(kind, raw)
                if val is None and not nz.is_missing(raw):
                    ctx.issue(kind="value_unrecognised", message=f"Value not in the '{kind}' vocabulary",
                              source_id=src["id"], ref=ref, table=spec.name, value=raw)
        elif "compute" in rule and rule["compute"] == "capacity":
            annual = nz.to_float(row.get(rule["annual"]))
            rate, hours = nz.to_float(row.get(rule["rate"])), nz.to_float(row.get(rule["hours"]))
            if annual is not None:
                val = annual
            elif rate is not None and hours is not None:
                val = round(rate * hours, -3)
                ctx.issue(kind="capacity_computed", message=f"Capacity = speed {rate:g} × {hours:g} h",
                          source_id=src["id"], ref=ref, table=spec.name)
        elif "line_label" in rule:
            n = nz.line_number(row.get(rule["line_label"]))
            val = f"{rec['site_id']}_L{n}" if n is not None and rec.get("site_id") else None
        elif "convert" in rule and rule["convert"] == "volume_to_bottles":
            q = nz.to_float(raw)
            unit = nz.unit_key(row.get(rule["unit_from"], ""))
            u = vocab["volume_units"].get(unit)
            if q is None:
                val = None
            elif u is None:
                ctx.issue(kind="unit_unknown", message=f"Unknown volume unit: {row.get(rule['unit_from'])}",
                          source_id=src["id"], ref=ref, table=spec.name, value=raw)
            elif "bottles" in u:
                val = q * u["bottles"]
            else:
                lpb, fallback = _lpb(ctx, rec.get("product_id"))
                val = q * u["liters"] / lpb
                if fallback:
                    ctx.issue(kind="default_bottle_size_used",
                              message=f"Bottle size unknown for {rec.get('product_id')}: {lpb} L/btl used",
                              source_id=src["id"], ref=ref, table=spec.name, key=rec.get("product_id"))
        elif "convert" in rule and rule["convert"] == "rate":
            q = nz.to_float(raw)
            u = vocab["rate_units"].get(nz.unit_key(row.get(rule["unit_from"], "")))
            if q is not None and u is None:
                ctx.issue(kind="unit_unknown", message=f"Unknown rate unit: {row.get(rule['unit_from'])}",
                          source_id=src["id"], ref=ref, table=spec.name)
            val = None if (q is None or u is None) else q * u["factor"]
        elif "convert_unit_label" in rule:
            u = vocab["rate_units"].get(nz.unit_key(raw)) if not nz.is_missing(raw) else None
            val = u["unit"] if u else None
        else:
            val = _parse(raw, rule.get("parse", spec.fields.get(f, "str")))
            if val is not None and rule.get("multiply"):
                val = val * rule["multiply"]
            if val is not None and rule.get("scale_by_sheet"):
                val = val * src.get("sheet_scale", {}).get(sheet, 1)
            if val is not None and rule.get("abs") and isinstance(val, (int, float)) and val < 0:
                ctx.issue(kind="negative_value_flipped", message=f"{f} entered as negative, absolute value used",
                          source_id=src["id"], ref=ref, table=spec.name, value=val)
                val = abs(val)
        rec[f] = val
    if any(nz.is_missing(rec.get(k)) for k in spec.key):
        return None
    return rec


def _extract(ctx: _Ctx, src: dict, spec: TableSpec) -> list[dict]:
    out: list[dict] = []
    n_in = n_drop = n_dup = 0
    fname = Path(src["file"]).name.replace("{template}", Path(ctx.mapping["paths"]["template"]).name)
    for sheet, df, first_line in _read(ctx, src):
        df = df.dropna(how="all")
        n_in += len(df)
        if "drop_rows" in src:
            col, rx = src["drop_rows"]["column"], src["drop_rows"]["regex"]
            mask = df[col].astype(str).str.strip().str.lower().str.match(rx)
            for idx in df.index[mask]:
                ctx.issue(kind="total_row_removed", message="Total / subtotal row ignored",
                          source_id=src["id"], ref=f"{fname}!{sheet}!L{idx + first_line}", table=spec.name,
                          value=df.at[idx, col])
            n_drop += int(mask.sum())
            df = df[~mask]
        if src.get("dedupe_exact"):
            dup = df.duplicated(keep="first")
            for idx in df.index[dup]:
                ctx.issue(kind="exact_duplicate_removed", message="Row strictly identical to a previous one",
                          source_id=src["id"], ref=f"{fname}!{sheet}!L{idx + first_line}", table=spec.name)
            n_dup += int(dup.sum())
            df = df[~dup]
        for idx, row in df.iterrows():
            ref = f"{fname}!{sheet}!L{idx + first_line}"
            rec = _record_from_row(ctx, src, spec, row, sheet, ref)
            if rec is not None:
                out.append(rec)
    ctx.source_log.append(dict(source_id=src["id"], source_type=src["source_type"], table=spec.name, file=fname,
                               rows_read=n_in, rows_dropped_total=n_drop, rows_duplicates=n_dup, records=len(out)))
    return out


# --------------------------------------------------------------------------- #
# Merging
# --------------------------------------------------------------------------- #
def _aggregate(spec: TableSpec, recs: list[dict]) -> list[dict]:
    if not recs:
        return []
    df = pd.DataFrame(recs)
    for f in spec.value_fields:
        df[f] = pd.to_numeric(df[f], errors="coerce")
    agg = {f: (lambda s: s.sum(min_count=1)) for f in spec.value_fields}
    agg["_ref"] = lambda s: s.iloc[0] + (f" (+{len(s) - 1})" if len(s) > 1 else "")
    g = df.groupby(list(spec.key), dropna=False, sort=False).agg(agg).reset_index()
    return g.to_dict("records")


def _differs(a, b) -> bool:
    fa, fb = nz.to_float(a) if not isinstance(a, bool) else None, nz.to_float(b) if not isinstance(b, bool) else None
    if fa is not None and fb is not None:
        return abs(fa - fb) > REL_TOL * max(abs(fa), abs(fb), 1e-9)
    return nz.norm_text(a) != nz.norm_text(b)


def _merge(ctx: _Ctx, spec: TableSpec, cands: list[tuple[str, str, dict]],
           lineage: list, conflicts: list) -> pd.DataFrame:
    """cands = [(source_type, source_id, record)]; field-by-field merge."""
    prio = ctx.mapping["priority"].get(spec.name, ctx.mapping["priority"]["default"])
    rank = {s: i for i, s in enumerate(prio)}
    by_key: dict[tuple, list] = {}
    for stype, sid, rec in sorted(cands, key=lambda c: rank.get(c[0], 99)):
        by_key.setdefault(tuple(rec[k] for k in spec.key), []).append((stype, sid, rec))
    rows = []
    for key, items in by_key.items():
        kstr = "|".join(str(k) for k in key)
        row = dict(zip(spec.key, key))
        used = set()
        for f in spec.fields:
            if f in spec.key:
                continue
            filled = [(st, sid, r[f], r["_ref"]) for st, sid, r in items if not nz.is_missing(r.get(f))]
            if not filled:
                row[f] = None
                continue
            st, sid, val, ref = filled[0]
            row[f] = val
            used.add(st)
            lineage.append(dict(table=spec.name, key=kstr, field=f, value=val, source_type=st, source_id=sid, ref=ref))
            for _st2, sid2, val2, ref2 in filled[1:]:
                if _differs(val, val2):
                    fa, fb = nz.to_float(val), nz.to_float(val2)
                    rel = None if fa is None or fb is None or not fa else round((fb - fa) / abs(fa), 4)
                    conflicts.append(dict(table=spec.name, key=kstr, field=f, chosen_value=val, chosen_source=sid,
                                          chosen_ref=ref, other_value=val2, other_source=sid2, other_ref=ref2,
                                          rel_diff=rel))
        row["_sources"] = used
        rows.append(row)
    return pd.DataFrame(rows, columns=spec.columns + ["_sources"])


def _apply_assumptions(ctx: _Ctx, spec: TableSpec, df: pd.DataFrame, lineage: list) -> pd.DataFrame:
    for target, rule in (ctx.assumptions.get("fill") or {}).items():
        table, f = target.split(".")
        if table != spec.name or f not in df.columns:
            continue
        for i in df.index[df[f].isna()]:
            if rule["rule"] == "constant":
                val = rule["value"]
            elif rule["rule"] == "product_of_factors":
                factors = [levels.get(df.at[i, fld]) for fld, levels in rule["factors"].items()]
                val = None
                if all(x is not None for x in factors):
                    val = 1.0
                    for x in factors:
                        val *= x
                    val = round(val, rule.get("round", 4))
            else:
                val = rule["values"].get(df.at[i, rule["field"]])
            if val is None:
                continue
            df.at[i, f] = val
            df.at[i, "_sources"] = set(df.at[i, "_sources"]) | {"assumption"}
            lineage.append(dict(table=spec.name, key="|".join(str(df.at[i, k]) for k in spec.key), field=f,
                                value=val, source_type="assumption", source_id=f"assumptions.yaml:{target}",
                                ref=rule.get("rationale", "")))
    return df


def _apply_corrections(ctx: _Ctx, spec: TableSpec, df: pd.DataFrame, lineage: list) -> pd.DataFrame:
    """Consultant corrections (rule A21, proposed): highest priority, applied after the merge and before the
    assumptions, each one traced in `_lineage` with the value it replaces. See `corrections.py`."""
    cor = ctx.corrections
    if cor is None or cor.empty:
        return df
    cor = corr.latest(cor[cor.table == spec.name])
    if cor.empty:
        return df
    keys = df[list(spec.key)].astype(str).agg("|".join, axis=1) if len(df) else pd.Series(dtype=str)
    pos = {k: i for i, k in zip(df.index, keys)}
    for _, c in cor.iterrows():
        sid = f"{Path(ctx.corrections_path or corr.DEFAULT_PATH).name}:L{c.line}"
        why = ""
        if not c.author.strip() or not c.reason.strip():
            why = "author and reason are required"
        elif c.key not in pos:
            why = f"key '{c.key}' not found in {spec.name} (a correction never creates a row)"
        if not why:
            try:
                val = corr.parse(spec.name, c.field, c.value)
            except corr.CorrectionError as e:
                why = str(e)
        if why:
            ctx.issue(kind="correction_not_applied", message=f"Manual correction not applied: {why}",
                      source_id=sid, ref=sid, table=spec.name, key=c.key, value=c.value)
            continue
        i = pos[c.key]
        old = [e for e in lineage if e["table"] == spec.name and e["key"] == c.key and e["field"] == c.field]
        lineage[:] = [e for e in lineage if not (e["table"] == spec.name and e["key"] == c.key
                                                 and e["field"] == c.field)]
        prev = df.at[i, c.field]
        replaced = (f"replaces {prev!s} ({old[0]['source_id']} {old[0]['ref']})".strip() if old and not nz.is_missing(prev)
                    else "fills an empty value")
        df[c.field] = df[c.field].astype(object)
        df.at[i, c.field] = val
        df.at[i, "_sources"] = set(df.at[i, "_sources"]) | {corr.SOURCE_TYPE}
        hist = f"; supersedes {c.superseded} earlier correction(s)" if c.superseded else ""
        lineage.append(dict(table=spec.name, key=c.key, field=c.field, value=val, source_type=corr.SOURCE_TYPE,
                            source_id=sid, ref=f"by {c.author} on {c.timestamp}: {c.reason} | {replaced}{hist}"))
    return df


def _finalize(spec: TableSpec, df: pd.DataFrame) -> pd.DataFrame:
    for f, dtype in spec.fields.items():
        if dtype in ("float", "int"):
            df[f] = pd.to_numeric(df[f], errors="coerce")
        elif dtype == "bool":
            df[f] = df[f].astype("boolean")
    srcs = df.pop("_sources")
    df["source"] = [("mixed" if len(s) > 1 else next(iter(s)) if s else "") for s in srcs]
    missing_req = [", ".join(f for f in spec.required if pd.isna(r[f])) for _, r in df.iterrows()] \
        if spec.required else [""] * len(df)
    df["comment"] = [f"missing: {m}" if m else "" for m in missing_req]
    return df.sort_values(list(spec.key)).reset_index(drop=True)


# --------------------------------------------------------------------------- #
def run(mapping_path: Path | str = ROOT / "config" / "mapping.yaml", root: Path | str = ROOT,
        exclude_deliveries: tuple[str, ...] | list[str] = (),
        corrections_path: Path | str | None = None) -> IngestionResult:
    """`exclude_deliveries` leaves out the sources tagged with one of these `delivery` values in the mapping
    (e.g. ("round2",) to rebuild the view the consultant had before the client's second delivery).
    `corrections_path`: consultant corrections (default: `paths.manual_corrections` of the mapping,
    else config/manual_corrections.csv under `root`)."""
    root = Path(root)
    ld = lambda p: yaml.safe_load(Path(p).read_text(encoding="utf-8")) or {}
    mapping = ld(mapping_path)
    if exclude_deliveries:
        mapping["sources"] = [s for s in mapping["sources"] if s.get("delivery") not in set(exclude_deliveries)]
    aliases_path = root / mapping.get("paths", {}).get("site_aliases", "config/site_aliases.csv")
    ctx = _Ctx(root=root, mapping=mapping, assumptions=ld(root / "config" / "assumptions.yaml"),
               aliases=nz.load_site_aliases(aliases_path))
    ctx.country_resolver = nz.CountryResolver(nz.countries(), nz.vocabulary().get("country_aliases"))
    ctx.corrections_path = Path(corrections_path) if corrections_path else \
        root / mapping.get("paths", {}).get("manual_corrections", "config/manual_corrections.csv")
    ctx.corrections = corr.load(ctx.corrections_path)
    lineage: list[dict] = []
    conflicts: list[dict] = []

    for tname in TABLE_ORDER:
        spec = TABLES[tname]
        cands = []
        for src in [s for s in ctx.mapping["sources"] if s["table"] == tname]:
            recs = _extract(ctx, src, spec)
            if spec.aggregate:
                recs = _aggregate(spec, recs)
            cands += [(src["source_type"], src["id"], r) for r in recs]
            if tname == "sites":  # the site master is used to recognise labels in the following sources
                ctx.site_records += [r for r in recs if r.get("site_type")]
                if ctx.site_records:
                    ctx.site_resolver = nz.SiteResolver(pd.DataFrame(ctx.site_records), ctx.aliases)
        df = _merge(ctx, spec, cands, lineage, conflicts)
        df = _apply_corrections(ctx, spec, df, lineage)
        df = _apply_assumptions(ctx, spec, df, lineage)
        ctx.tables[tname] = _finalize(spec, df)

    # Cross-references: product codes used in volumes but absent from the product master
    known_p = set(ctx.tables["products"].product_id)
    for t in ("demand", "baseline_allocation"):
        for pid in sorted(set(ctx.tables[t].product_id) - known_p):
            ctx.issue(kind="product_not_in_master", message="Product used in volumes but absent from the product master",
                      table=t, key=pid)

    issues = pd.DataFrame([i.__dict__ for i in ctx.issues],
                          columns=["kind", "message", "source_id", "ref", "table", "key", "value"])
    return IngestionResult(
        tables=ctx.tables,
        lineage=pd.DataFrame(lineage, columns=["table", "key", "field", "value", "source_type", "source_id", "ref"]),
        conflicts=pd.DataFrame(conflicts, columns=["table", "key", "field", "chosen_value", "chosen_source", "chosen_ref",
                                                   "other_value", "other_source", "other_ref", "rel_diff"]),
        issues=issues,
        sources=pd.DataFrame(ctx.source_log))
