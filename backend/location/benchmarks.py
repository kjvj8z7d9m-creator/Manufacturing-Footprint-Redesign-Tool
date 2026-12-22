"""Generic benchmark database (step 10): data contract, Excel template, import and validation.

Early in an engagement the client's cost data is incomplete. The team keeps a *generic* benchmark database —
labour, energy, real estate, site archetypes, operating norms and logistics rates by country / region — that
is not client data. The Center of Gravity (backend/location/cog.py) and, later, greenfield candidates in the
network optimisation (step 12) read it.

Data contract (one sheet per table; every row also carries `source`, `year`, `currency`, `confidence`
(high / medium / low) and a free `comment`):

| table           | key                         | content                                                                 |
|-----------------|-----------------------------|-------------------------------------------------------------------------|
| locations       | location_id                 | country (ISO2), region, city, lat, lon, currency, fx_to_eur             |
| labour          | country, location_id        | fully loaded cost per FTE per year (operator / technician / supervisor), annual hours. `location_id` empty = whole country; filled = override for that location |
| energy          | country                     | electricity and gas price per MWh                                       |
| real_estate     | country                     | land per m², plant and warehouse construction per m², country cost index |
| site_archetypes | archetype                   | per capacity unit (capacity_unit_bottles, e.g. 1 M bottles / year): equipment capex, FTE by role, m² of plant / warehouse / land; per site: fixed overhead per year, site capex; module (line) size, min / max modules per site, build lead time |
| operating_norms | archetype                   | electricity and gas kWh per bottle                                      |
| logistics       | region, flow_type           | road cost per unit per km, sea fixed cost per unit + per km beyond `sea_threshold_km`, detour factor (flow_type bulk: unit = litre; finished: unit = bottle) |

Money fields are entered in the row's `currency` and converted to EUR on import with the `fx_to_eur` of the
`locations` table (EUR per unit of currency). The conversion is listed (info finding); a currency without a
rate is blocking. Ratios (cost index, detour, fx itself) are not converted.

Import never fills a value: a missing benchmark stays missing and is reported as a finding (severities and
plausible ranges in `config/benchmarks.yaml`), in the spirit of backend/quality/.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd
import yaml
from openpyxl import Workbook
from openpyxl.comments import Comment
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

from backend.paths import data_path

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CFG = ROOT / "config" / "benchmarks.yaml"
COUNTRIES_PATH = ROOT / "config" / "reference" / "countries.csv"
META_FIELDS = ("source", "year", "currency", "confidence")
ARCHETYPES = ("distillery", "bottling", "dc")
FLOW_TYPES = ("bulk", "finished")
EXAMPLE_TAG = "EXAMPLE"


@dataclass(frozen=True)
class Field:
    name: str
    dtype: str                 # str | float | int
    required: bool
    description: str
    example: object = None
    money: bool = False        # converted to EUR with the row's currency
    signed: bool = False       # negative values allowed (coordinates)


@dataclass(frozen=True)
class BenchTable:
    name: str
    key: tuple[str, ...]
    fields: tuple[Field, ...]
    description: str

    @property
    def columns(self) -> list[str]:
        return [f.name for f in self.fields] + [m for m in META_FIELDS if m not in self.field_names] + ["comment"]

    @property
    def field_names(self) -> list[str]:
        return [f.name for f in self.fields]

    @property
    def required(self) -> list[str]:
        return [f.name for f in self.fields if f.required]

    @property
    def money(self) -> list[str]:
        return [f.name for f in self.fields if f.money]


F = Field
TABLES: dict[str, BenchTable] = {t.name: t for t in [
    BenchTable("locations", ("location_id",), (
        F("location_id", "str", True, "Identifier, LOC_<ISO2>[_<n>]", "LOC_XX"),
        F("country", "str", True, "ISO2 country code (config/reference/countries.csv)", "FR"),
        F("region", "str", True, "Reference region of the country (countries.csv) — selects logistics rates", "Europe West"),
        F("city", "str", True, "Representative city (a generic city, not a site)", "Lyon"),
        F("lat", "float", True, "Latitude (decimal degrees)", 45.76, signed=True),
        F("lon", "float", True, "Longitude (decimal degrees)", 4.84, signed=True),
        F("currency", "str", True, "Local currency (ISO 4217)", "EUR"),
        F("fx_to_eur", "float", True, "EUR per 1 unit of the currency", 1.0),
    ), "Candidate locations: one representative city per country or region"),
    BenchTable("labour", ("country", "location_id"), (
        F("country", "str", True, "ISO2 country code", "FR"),
        F("location_id", "str", False, "Empty = whole country; filled = override for that location only", None),
        F("operator_cost_per_fte", "float", True, "Fully loaded annual cost of an operator", 45000, True),
        F("technician_cost_per_fte", "float", True, "Fully loaded annual cost of a technician", 55000, True),
        F("supervisor_cost_per_fte", "float", True, "Fully loaded annual cost of a supervisor", 70000, True),
        F("annual_hours", "float", False, "Annual working hours per FTE (information)", 1600),
    ), "Labour cost by country (or location)"),
    BenchTable("energy", ("country",), (
        F("country", "str", True, "ISO2 country code", "FR"),
        F("electricity_per_mwh", "float", True, "Industrial electricity price per MWh", 120, True),
        F("gas_per_mwh", "float", True, "Industrial gas price per MWh", 50, True),
    ), "Industrial energy prices by country"),
    BenchTable("real_estate", ("country",), (
        F("country", "str", True, "ISO2 country code", "FR"),
        F("land_per_m2", "float", True, "Industrial land per m²", 60, True),
        F("plant_construction_per_m2", "float", True, "Construction of a production building per m²", 1300, True),
        F("warehouse_construction_per_m2", "float", True, "Construction of a warehouse per m²", 650, True),
        F("country_cost_index", "float", True,
          "Local cost index (1.00 = Western Europe), applied to the site capex and the site overhead (equipment is priced globally)", 1.0),
    ), "Real estate and local cost level by country"),
    BenchTable("site_archetypes", ("archetype",), (
        F("archetype", "str", True, "distillery | bottling | dc", "bottling"),
        F("capacity_unit_bottles", "float", True, "Size of one capacity unit (bottles a year), e.g. 1,000,000", 1e6),
        F("capex_per_capacity_unit", "float", True, "Equipment capex per capacity unit (global price)", 0.4e6, True),
        F("site_capex", "float", True, "One-off capex per site whatever its size (utilities, offices, yard)", 20e6, True),
        F("fixed_overhead_per_year", "float", True, "Site fixed overhead per year (before the country cost index)", 4e6, True),
        F("operator_fte_per_capacity_unit", "float", True, "Operators per capacity unit produced", 1.2),
        F("technician_fte_per_capacity_unit", "float", True, "Technicians per capacity unit produced", 0.3),
        F("supervisor_fte_per_capacity_unit", "float", True, "Supervisors per capacity unit produced", 0.1),
        F("plant_m2_per_capacity_unit", "float", True, "Production building m² per capacity unit", 150),
        F("warehouse_m2_per_capacity_unit", "float", True, "Warehouse m² per capacity unit", 200),
        F("land_m2_per_capacity_unit", "float", True, "Land m² per capacity unit", 600),
        F("lead_time_months", "float", True, "Build lead time of a new site (months)", 24),
        F("module_capacity_bottles", "float", True, "Capacity of one module (e.g. one line), bottles a year", 15e6),
        F("min_modules", "int", True, "Minimum modules on an open site", 1),
        F("max_modules", "int", True, "Maximum modules on one site", 12),
    ), "Generic site archetypes: capex, overhead, staffing and footprint per unit of capacity"),
    BenchTable("operating_norms", ("archetype",), (
        F("archetype", "str", True, "distillery | bottling | dc", "bottling"),
        F("electricity_kwh_per_bottle", "float", True, "Electricity per bottle", 0.05),
        F("gas_kwh_per_bottle", "float", True, "Gas per bottle", 0.03),
    ), "Energy consumption norms by archetype"),
    BenchTable("logistics", ("region", "flow_type"), (
        F("region", "str", True, "Reference region of the ORIGIN (countries.csv)", "Europe West"),
        F("flow_type", "str", True, "bulk (unit = litre) | finished (unit = bottle)", "finished"),
        F("road_cost_per_unit_km", "float", True, "Road rate per unit per km (up to sea_threshold_km)", 0.00008, True),
        F("sea_fixed_per_unit", "float", True, "Sea freight fixed cost per unit (beyond the threshold)", 0.03, True),
        F("sea_cost_per_unit_km", "float", True, "Sea freight cost per unit per km (beyond the threshold)", 0.000012, True),
        F("sea_threshold_km", "float", True, "Distance (after detour) above which the sea formula applies", 3000),
        F("detour_factor", "float", True, "Transport distance / straight-line distance", 1.3),
    ), "Transport rates by origin region and flow type"),
]}
# fields that are ratios or prices of a currency: never converted
NOT_CONVERTED = {"fx_to_eur", "country_cost_index"}


@dataclass
class Finding:
    check_id: str
    severity: str        # blocking | warning | info
    table: str
    key: str
    field: str
    message: str
    action: str = ""


@dataclass
class Benchmarks:
    """Typed benchmark tables, money fields in EUR (the original currency stays in `currency`)."""
    tables: dict[str, pd.DataFrame]
    findings: list[Finding] = field(default_factory=list)
    path: str = ""
    fingerprint: str = ""

    def __getitem__(self, name: str) -> pd.DataFrame:
        return self.tables[name]

    @property
    def findings_df(self) -> pd.DataFrame:
        return pd.DataFrame([f.__dict__ for f in self.findings],
                            columns=["check_id", "severity", "table", "key", "field", "message", "action"])

    @property
    def status(self) -> str:
        sev = {f.severity for f in self.findings}
        return "blocking" if "blocking" in sev else "warning" if "warning" in sev else "ok"

    @property
    def blocking(self) -> list[Finding]:
        return [f for f in self.findings if f.severity == "blocking"]


def load_config(path: Path | str = DEFAULT_CFG) -> dict:
    return yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}


def countries(path: Path | str = COUNTRIES_PATH) -> pd.DataFrame:
    return pd.read_csv(path, keep_default_na=False)


# --------------------------------------------------------------------------- #
# Template
# --------------------------------------------------------------------------- #
REQUIRED_FILL = PatternFill("solid", fgColor="F4CCCC")
OPTIONAL_FILL = PatternFill("solid", fgColor="D9E2F3")
NOTE_FONT = Font(italic=True, color="666666")
META_DESCRIPTIONS = {
    "source": "Where the value comes from (report, database, quote…) — required for traceability",
    "year": "Year the value refers to",
    "currency": "Currency of the money fields of the row (ISO 4217)",
    "confidence": "high | medium | low",
    "comment": "Free comment",
}


def write_workbook(path: Path | str, data: dict[str, pd.DataFrame] | None = None, with_example: bool = True) -> Path:
    """Writes a benchmark workbook in the template layout: a README sheet, then one sheet per table with
    row 1 = field names, row 2 = required / optional, row 3 = description, then the data (or one example row,
    tagged EXAMPLE in `source`, which the import ignores)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    wb = Workbook()
    ws = wb.active
    ws.title = "README"
    lines = ["Generic benchmark database — template",
             "One sheet per table. Row 1: field names (do not rename). Row 2: required / optional. Row 3: description.",
             "Enter data from row 4. Delete the EXAMPLE row (rows whose source starts with EXAMPLE are ignored).",
             "Every row needs source, year, currency, confidence (high / medium / low). Money fields are in the "
             "row's currency; fx_to_eur (locations sheet) converts them to EUR.",
             "Import: python -m backend.location.benchmarks --check <file>  (findings: blocking / warning / info).",
             "Missing values are never filled by the tool: they are reported."]
    for i, t in enumerate(lines, start=1):
        ws.cell(i, 1, t).font = Font(bold=(i == 1), size=13 if i == 1 else 11)
    ws.cell(len(lines) + 2, 1, "Table").font = Font(bold=True)
    ws.cell(len(lines) + 2, 2, "Key").font = Font(bold=True)
    ws.cell(len(lines) + 2, 3, "Content").font = Font(bold=True)
    for i, tb in enumerate(TABLES.values(), start=len(lines) + 3):
        ws.cell(i, 1, tb.name)
        ws.cell(i, 2, ", ".join(tb.key))
        ws.cell(i, 3, tb.description)
    ws.column_dimensions["A"].width = 18
    ws.column_dimensions["C"].width = 90

    for name, spec in TABLES.items():
        sh = wb.create_sheet(name)
        cols = spec.columns
        desc = {f.name: f.description for f in spec.fields} | META_DESCRIPTIONS
        req = set(spec.required) | {"source", "year", "currency", "confidence"}
        for j, c in enumerate(cols, start=1):
            h = sh.cell(1, j, c)
            h.font = Font(bold=True)
            h.fill = REQUIRED_FILL if c in req else OPTIONAL_FILL
            h.comment = Comment(desc.get(c, ""), "template")
            sh.cell(2, j, "required" if c in req else "optional").font = NOTE_FONT
            sh.cell(3, j, desc.get(c, "")).font = NOTE_FONT
            sh.column_dimensions[get_column_letter(j)].width = max(14, min(32, len(c) + 4))
        sh.freeze_panes = "A4"
        df = (data or {}).get(name)
        if df is not None:
            for i, row in enumerate(df.reindex(columns=cols).itertuples(index=False), start=4):
                for j, v in enumerate(row, start=1):
                    if v is not None and not (isinstance(v, float) and np.isnan(v)) and v is not pd.NA:
                        sh.cell(i, j, v.item() if hasattr(v, "item") else v)
        elif with_example:
            ex = {f.name: f.example for f in spec.fields}
            ex |= {"source": f"{EXAMPLE_TAG} — delete this row", "year": 2026, "currency": "EUR",
                   "confidence": "medium", "comment": ""}
            for j, c in enumerate(cols, start=1):
                if ex.get(c) is not None:
                    sh.cell(4, j, ex[c]).font = NOTE_FONT
    wb.save(path)
    return path


# --------------------------------------------------------------------------- #
# Import + validation
# --------------------------------------------------------------------------- #
def _read_sheet(raw: pd.DataFrame) -> pd.DataFrame:
    df = raw.copy()
    df.columns = [str(c).strip() for c in df.columns]
    # drop the template's "required / optional" and description rows
    if len(df) and set(df.iloc[0].dropna().astype(str).str.lower()) <= {"required", "optional"}:
        df = df.iloc[2:]
    if "source" in df:
        df = df[~df.source.astype("string").fillna("").str.upper().str.startswith(EXAMPLE_TAG)]
    df = df.dropna(how="all")
    return df.reset_index(drop=True)


def _empty(v) -> bool:
    return v is None or v is pd.NA or (isinstance(v, float) and np.isnan(v)) or (isinstance(v, str) and not v.strip())


def fingerprint(tables: dict[str, pd.DataFrame]) -> str:
    h = hashlib.sha256()
    for name in TABLES:
        h.update(name.encode())
        h.update(tables[name].drop(columns=["comment"], errors="ignore").to_csv(index=False).encode())
    return h.hexdigest()


def load_benchmarks(path: Path | str | None = None, cfg: dict | None = None,
                    countries_path: Path | str = COUNTRIES_PATH) -> Benchmarks:
    """Reads a filled workbook into typed tables (money in EUR) and validates it. Never fills a value."""
    cfg = cfg or load_config()
    path = Path(path) if path else data_path(cfg.get("path", "data/benchmarks/benchmarks.xlsx"))
    sev = cfg.get("severity", {})
    ranges = cfg.get("ranges", {})
    levels = set(cfg.get("confidence_levels", ["high", "medium", "low"]))
    ref = countries(countries_path)
    known_iso, known_regions = set(ref.iso2), set(ref.region)
    findings: list[Finding] = []

    def add(kind, table, key, fld, msg, action=""):
        findings.append(Finding(kind, sev.get(kind, "warning"), table, str(key), fld, msg, action))

    sheets = pd.read_excel(path, sheet_name=None, keep_default_na=False, na_values=[""])
    tables: dict[str, pd.DataFrame] = {}
    for name, spec in TABLES.items():
        if name not in sheets:
            add("missing_table", name, "", "", f"sheet '{name}' not found", "Add the sheet (see the template)")
            tables[name] = pd.DataFrame(columns=spec.columns)
            continue
        df = _read_sheet(sheets[name])
        if df.empty:
            add("empty_table", name, "", "", f"sheet '{name}' has no data row", "Fill the sheet (see the template)")
        for c in spec.columns:
            if c not in df:
                if c in spec.required or c in ("source",):
                    add("missing_column", name, "", c, f"required column '{c}' missing")
                df[c] = pd.NA
        for f in spec.fields:
            if f.dtype in ("float", "int"):
                df[f.name] = pd.to_numeric(df[f.name], errors="coerce")
            else:
                df[f.name] = df[f.name].astype("string").str.strip().replace("", pd.NA)
        for m in ("source", "currency", "confidence", "comment"):
            df[m] = df[m].astype("string").str.strip()
        df["year"] = pd.to_numeric(df["year"], errors="coerce")
        df["confidence"] = df.confidence.str.lower()
        df["comment"] = df.comment.fillna("")
        tables[name] = df[spec.columns].reset_index(drop=True)

    # ---- row-level checks
    for name, spec in TABLES.items():
        df = tables[name]
        keys = df[list(spec.key)].astype("string").fillna("").agg("|".join, axis=1) if len(df) else pd.Series(dtype=str)
        for i, row in df.iterrows():
            k = keys.iloc[i]
            for req in spec.required:
                if _empty(row[req]):
                    add("missing_required", name, k, req, f"required value '{req}' missing",
                        "Provide the benchmark (it is never filled by the tool)")
            if _empty(row["source"]):
                add("missing_source", name, k, "source", "no source: the value cannot be traced", "Add the source")
            if _empty(row["year"]):
                add("missing_year", name, k, "year", "no year")
            elif row["year"] < cfg.get("reference_year", 2026) - cfg.get("max_age_years", 5):
                add("old_benchmark", name, k, "year", f"benchmark from {int(row['year'])}", "Refresh if possible")
            if _empty(row["confidence"]):
                add("missing_confidence", name, k, "confidence", "no confidence level")
            elif row["confidence"] not in levels:
                add("bad_confidence", name, k, "confidence", f"confidence '{row['confidence']}' not in {sorted(levels)}")
            if "country" in spec.field_names and not _empty(row["country"]) and row["country"] not in known_iso:
                add("unknown_country", name, k, "country", f"unknown country '{row['country']}' (ISO2 expected)",
                    "Use an ISO2 code of config/reference/countries.csv")
            if "region" in spec.field_names and not _empty(row["region"]) and row["region"] not in known_regions:
                add("unknown_region", name, k, "region", f"region '{row['region']}' not in countries.csv")
            for f in spec.fields:
                v = row[f.name]
                if f.dtype in ("float", "int") and not _empty(v) and v < 0 and not f.signed:
                    add("negative_value", name, k, f.name, f"negative value {v:g}", "Correct the value")
        dup = keys[keys.duplicated(keep=False)] if len(df) else keys
        for k in sorted(set(dup)):
            add("duplicate_key", name, k, ",".join(spec.key), "same key on several rows")
        if name in ("site_archetypes", "operating_norms"):
            for k, a in zip(keys, df.archetype):
                if not _empty(a) and a not in ARCHETYPES:
                    add("missing_required", name, k, "archetype", f"archetype '{a}' not in {ARCHETYPES}")
        if name == "logistics":
            for k, ft in zip(keys, df.flow_type):
                if not _empty(ft) and ft not in FLOW_TYPES:
                    add("missing_required", name, k, "flow_type", f"flow_type '{ft}' not in {FLOW_TYPES}")
        if name == "site_archetypes":
            for k, lo, hi in zip(keys, df.min_modules, df.max_modules):
                if not _empty(lo) and not _empty(hi) and lo > hi:
                    add("bad_modules", name, k, "min_modules", f"min_modules {lo:g} > max_modules {hi:g}")

    # ---- currency conversion (money fields → EUR) with the locations' fx
    loc = tables["locations"]
    fx_rows = loc[loc.currency.notna() & loc.fx_to_eur.notna() & (loc.fx_to_eur > 0)]
    fx: dict[str, float] = {}
    for cur, g in fx_rows.groupby("currency"):
        if g.fx_to_eur.nunique() > 1:
            add("inconsistent_fx", "locations", cur, "fx_to_eur",
                f"currency {cur} has {g.fx_to_eur.nunique()} different rates; the first one is used",
                "Use one rate per currency")
        fx[str(cur)] = float(g.fx_to_eur.iloc[0])
    fx.setdefault("EUR", 1.0)
    for name, spec in TABLES.items():
        money = [m for m in spec.money if m not in NOT_CONVERTED]
        if not money:
            continue
        df = tables[name]
        rate = df.currency.map(lambda c: fx.get(str(c)) if not _empty(c) else np.nan).astype(float)
        bad = rate.isna() & df[money].notna().any(axis=1)
        keys = df[list(spec.key)].astype("string").fillna("").agg("|".join, axis=1) if len(df) else pd.Series(dtype=str)
        for k, cur in zip(keys[bad], df.currency[bad]):
            add("unknown_currency", name, k, "currency",
                f"currency '{cur}' has no fx_to_eur in the locations sheet: money values left out")
        converted = (~bad) & (rate != 1.0)
        if converted.any():
            findings.append(Finding("currency_converted", "info", name, f"{int(converted.sum())} row(s)", ",".join(money),
                                    "money fields converted to EUR with fx_to_eur of the locations sheet"))
        for m in money:
            df[m] = df[m] * rate
        tables[name] = df

    # ---- plausible ranges (after conversion: money fields in EUR)
    for name, spec in TABLES.items():
        df = tables[name]
        keys = df[list(spec.key)].astype("string").fillna("").agg("|".join, axis=1) if len(df) else pd.Series(dtype=str)
        for f in spec.fields:
            lo_hi = ranges.get(f"{name}.{f.name}")
            if not lo_hi or f.dtype not in ("float", "int"):
                continue
            lo, hi = float(lo_hi[0]), float(lo_hi[1])
            v = df[f.name]
            out = v.notna() & ((v < lo) & ((v >= 0) | f.signed) | (v > hi))
            for k, x in zip(keys[out], v[out]):
                add("out_of_range", name, k, f.name, f"{x:g}{' EUR' if f.money else ''} outside the plausible range "
                    f"[{lo:g}, {hi:g}]", "Check the value, its unit and its currency")

    # ---- coverage: every location needs labour, energy, real estate and logistics
    lab, en, re_, lg = tables["labour"], tables["energy"], tables["real_estate"], tables["logistics"]
    lg_regions = set(lg.region[lg.flow_type == "finished"].dropna())
    for _, r in loc.iterrows():
        miss = []
        if r.country not in set(lab.country.dropna()):
            miss.append("labour")
        if r.country not in set(en.country.dropna()):
            miss.append("energy")
        if r.country not in set(re_.country.dropna()):
            miss.append("real_estate")
        if r.region not in lg_regions:
            miss.append("logistics (finished)")
        if miss:
            add("coverage_gap", "locations", r.location_id, "",
                f"no {', '.join(miss)} benchmark: this location cannot be a candidate", "Add the benchmark rows")

    return Benchmarks(tables=tables, findings=findings, path=str(path), fingerprint=fingerprint(tables))


def summary(b: Benchmarks) -> dict:
    """Small dict for the API / CLI: status, row counts, findings by severity."""
    f = b.findings_df
    return dict(path=b.path, status=b.status, fingerprint=b.fingerprint,
                tables=[dict(table=n, rows=len(b.tables[n]), description=TABLES[n].description) for n in TABLES],
                findings_by_severity={s: int((f.severity == s).sum()) for s in ("blocking", "warning", "info")})


def main(argv=None):
    import argparse

    ap = argparse.ArgumentParser(description="Generic benchmark database: template and import check")
    ap.add_argument("--template", nargs="?", const="", default=None,
                    help="write the empty template (default data/templates/benchmarks_template.xlsx)")
    ap.add_argument("--check", nargs="?", const="", default=None,
                    help="import and validate a workbook (default data/benchmarks/benchmarks.xlsx)")
    args = ap.parse_args(argv)
    cfg = load_config()
    if args.template is not None:
        out = write_workbook(Path(args.template) if args.template else data_path(cfg["template_path"]))
        print(f"Template written: {out}")
    if args.check is not None or args.template is None:
        b = load_benchmarks(args.check or None, cfg)
        s = summary(b)
        print(f"Benchmarks {b.path}: {s['status'].upper()} — {s['findings_by_severity']}")
        for t in s["tables"]:
            print(f"  {t['table']:16s} {t['rows']:4d} rows")
        for f in b.findings[:40]:
            print(f"  [{f.severity}] {f.check_id} {f.table} {f.key} {f.field}: {f.message}")
        if b.status == "blocking":
            raise SystemExit(2)


if __name__ == "__main__":
    main()
