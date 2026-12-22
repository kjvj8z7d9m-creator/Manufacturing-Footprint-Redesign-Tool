"""Greenfield focus region (option): fine siting of a greenfield inside one region on NON-FINANCIAL criteria.

The network optimisation (greenfield option) and the Center of Gravity choose countries / regions on cost. This
module comes after: a *focus study* = one region + a few candidate locations (cities, industrial zones), scored on
the criteria of config/greenfield_focus.yaml (labour, logistics, utilities & ESG, risks & incentives) with weights
set in a workshop. Scoring maths: backend/location/focus_scoring.py.

Candidates come from (a) the greenfield sites opened by an optimisation run (scenario library, GREENFIELD sheet)
and / or (b) locations the consultant adds by hand or imports with the values template.

Storage (data folder, never Git): <data>/greenfield_focus/<study_id>/
    study.json     label, region, candidates, weight overrides, created / updated
    values.json    one entry per (candidate, criterion) with a value: value, source, comment, updated_at
    results.json   last computed scorecard (written when weights or values are saved)

No silent completion: a missing value stays missing; the score is computed on the criteria that have a value, the
coverage is shown and the missing values are listed as items to collect. The optional cost view (from the generic
benchmark database) is shown alongside, never mixed into the score.
"""
from __future__ import annotations

import io
import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import yaml
from openpyxl import Workbook, load_workbook
from openpyxl.comments import Comment
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

from backend.optimization import library
from backend.paths import data_path

from . import focus_scoring as fs

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CFG = ROOT / "config" / "greenfield_focus.yaml"
COUNTRIES_PATH = ROOT / "config" / "reference" / "countries.csv"
CANDIDATE_FIELDS = ("candidate_id", "name", "country", "region", "lat", "lon")
ORIGINS = ("run", "manual", "import")
TEMPLATE_SHEET, CRITERIA_SHEET = "values", "criteria"
_CID = re.compile(r"^CAND_(\d+)$")


class StudyError(ValueError):
    """Invalid study input (refused, nothing written)."""


def load_config(path: Path | str = DEFAULT_CFG) -> dict:
    return yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}


def criteria(cfg: dict) -> tuple[list[fs.Group], list[fs.Criterion]]:
    return fs.parse_criteria(cfg)


def studies_dir(cfg: dict, data: Path | None = None) -> Path:
    """<data folder>/greenfield_focus (config output_dir; `data` overrides the data folder)."""
    return data_path(cfg.get("output_dir", "data/greenfield_focus"), data=data)


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _countries(path: Path = COUNTRIES_PATH) -> pd.DataFrame:
    return pd.read_csv(path, keep_default_na=False)


# --------------------------------------------------------------------------- #
# Candidates
# --------------------------------------------------------------------------- #
def _num(v: Any) -> float | None:
    if v is None or (isinstance(v, str) and not v.strip()):
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return None if np.isnan(x) else x


def check_candidate(c: dict, known_iso: set[str]) -> dict:
    """A clean candidate dict, or StudyError. Region is free text (e.g. an industrial zone's region)."""
    name = str(c.get("name") or "").strip()
    country = str(c.get("country") or "").strip().upper()
    lat, lon = _num(c.get("lat")), _num(c.get("lon"))
    if not name:
        raise StudyError("a candidate needs a name")
    if country not in known_iso:
        raise StudyError(f"candidate '{name}': unknown country '{country}' (ISO2 of config/reference/countries.csv)")
    if lat is None or lon is None or not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise StudyError(f"candidate '{name}': lat / lon missing or out of range")
    origin = str(c.get("origin") or "manual")
    if origin not in ORIGINS:
        raise StudyError(f"candidate '{name}': origin must be one of {ORIGINS}")
    return dict(candidate_id=str(c.get("candidate_id") or ""), name=name, country=country,
                region=str(c.get("region") or "").strip(), lat=lat, lon=lon, origin=origin,
                run_id=c.get("run_id") or None, location_id=c.get("location_id") or None,
                note=str(c.get("note") or ""))


def _assign_ids(cands: list[dict]) -> list[dict]:
    used = {c["candidate_id"] for c in cands if _CID.match(c.get("candidate_id") or "")}
    n = max([int(_CID.match(u).group(1)) for u in used] + [0])  # type: ignore[union-attr]
    seen: set[str] = set()
    out = []
    for c in cands:
        cid = c.get("candidate_id") or ""
        if not _CID.match(cid) or cid in seen:
            n += 1
            cid = f"CAND_{n:02d}"
        seen.add(cid)
        out.append({**c, "candidate_id": cid})
    return out


def run_greenfields(scenarios_dir: Path) -> list[dict]:
    """Optimisation runs of the scenario library whose results hold greenfield sites, with the sites opened."""
    out = []
    for meta in library.list_runs(scenarios_dir):
        rd = library.resolve(scenarios_dir, meta["run_id"])
        if rd is None:
            continue
        try:
            js = json.loads((rd / "results.json").read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        rows = [r for r in js.get("greenfield") or [] if r.get("site_id")]
        if not rows:
            continue
        opened = [dict(site_id=r["site_id"], location_id=r.get("location_id"), name=r.get("city") or r.get("name"),
                       country=r.get("country"), region=r.get("region"), lat=r.get("lat"), lon=r.get("lon"),
                       volume_after=r.get("volume_after"), modules_built=r.get("modules_built"))
                  for r in rows if int(r.get("opened") or 0) == 1]
        out.append(dict(run_id=meta["run_id"], label=meta.get("label") or meta.get("scenario"),
                        created_at=meta.get("created_at"), candidates=len(rows), opened=opened))
    return out


def candidates_from_run(scenarios_dir: Path, run_id: str, site_ids: list[str] | None = None) -> list[dict]:
    runs = {r["run_id"]: r for r in run_greenfields(scenarios_dir)}
    if run_id not in runs:
        raise StudyError(f"run '{run_id}' not found or without greenfield sites")
    sel = [o for o in runs[run_id]["opened"] if not site_ids or o["site_id"] in site_ids]
    if not sel:
        raise StudyError(f"run '{run_id}' opened no greenfield site")
    return [dict(name=o["name"], country=o["country"], region=o.get("region") or "", lat=o["lat"], lon=o["lon"],
                 origin="run", run_id=run_id, location_id=o.get("location_id"),
                 note=f"greenfield {o['site_id']} opened by run {run_id}") for o in sel]


# --------------------------------------------------------------------------- #
# Study storage
# --------------------------------------------------------------------------- #
class StudyStore:
    def __init__(self, root: Path, cfg: dict, countries_path: Path = COUNTRIES_PATH):
        self.root = Path(root)
        self.cfg = cfg
        self.groups, self.crits = criteria(cfg)
        self.known_iso = set(_countries(countries_path).iso2)

    # ---- paths
    def dir(self, study_id: str) -> Path:
        if not library.valid_id(study_id):
            raise KeyError(study_id)
        d = self.root / study_id
        if not d.resolve().is_relative_to(self.root.resolve()) or not (d / "study.json").exists():
            raise KeyError(study_id)
        return d

    def _write(self, d: Path, name: str, obj: Any) -> None:
        d.mkdir(parents=True, exist_ok=True)
        tmp = d / f".{name}.tmp"
        tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
        tmp.replace(d / name)

    @staticmethod
    def _read(d: Path, name: str, default: Any) -> Any:
        p = d / name
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else default

    # ---- CRUD
    def all(self) -> list[dict]:
        if not self.root.exists():
            return []
        out = []
        for d in sorted(self.root.iterdir(), key=lambda p: p.name, reverse=True):
            if (d / "study.json").exists():
                s = self._read(d, "study.json", {})
                out.append(dict(study_id=d.name, label=s.get("label"), region=s.get("region"),
                                candidates=len(s.get("candidates", [])), created_at=s.get("created_at"),
                                updated_at=s.get("updated_at"), source_run_id=s.get("source_run_id")))
        return out

    def create(self, label: str, region: str, candidates: list[dict], source_run_id: str | None = None,
               study_id: str | None = None) -> dict:
        label, region = (label or "").strip(), (region or "").strip()
        if not label:
            raise StudyError("a study needs a label")
        if not region:
            raise StudyError("a study needs a region")
        cands = self._check_candidates(candidates)
        self.root.mkdir(parents=True, exist_ok=True)
        sid = study_id or library.new_run_id(self.root, label)
        if not library.valid_id(sid) or (self.root / sid).exists():
            raise StudyError(f"study id '{sid}' invalid or already used")
        study: dict[str, Any] = dict(study_id=sid, label=label, region=region, source_run_id=source_run_id, candidates=cands,
                     weights=dict(groups={}, criteria={}), created_at=_now(), updated_at=_now())
        d = self.root / sid
        self._write(d, "study.json", study)
        self._write(d, "values.json", [])
        self.save_results(sid)
        return study

    def _check_candidates(self, candidates: list[dict]) -> list[dict]:
        mx = int(self.cfg.get("max_candidates", 15))
        if len(candidates) > mx:
            raise StudyError(f"at most {mx} candidates per study (config/greenfield_focus.yaml: max_candidates)")
        return _assign_ids([check_candidate(c, self.known_iso) for c in candidates])

    def get(self, study_id: str) -> dict:
        return self._read(self.dir(study_id), "study.json", {})

    def values(self, study_id: str) -> list[dict]:
        return self._read(self.dir(study_id), "values.json", [])

    def set_candidates(self, study_id: str, candidates: list[dict]) -> dict:
        d = self.dir(study_id)
        s = self.get(study_id)
        s["candidates"] = self._check_candidates(candidates)
        keep = {c["candidate_id"] for c in s["candidates"]}
        s["updated_at"] = _now()
        self._write(d, "study.json", s)
        self._write(d, "values.json", [v for v in self.values(study_id) if v["candidate_id"] in keep])
        self.save_results(study_id)
        return s

    def update(self, study_id: str, label: str | None = None, region: str | None = None) -> dict:
        d = self.dir(study_id)
        s = self.get(study_id)
        if label is not None and label.strip():
            s["label"] = label.strip()
        if region is not None and region.strip():
            s["region"] = region.strip()
        s["updated_at"] = _now()
        self._write(d, "study.json", s)
        return s

    def check_weights(self, weights: dict | None) -> dict:
        w = weights or {}
        gids, cids = {g.id for g in self.groups}, {c.id for c in self.crits}
        out: dict[str, dict[str, float]] = dict(groups={}, criteria={})
        for kind, known in (("groups", gids), ("criteria", cids)):
            for k, v in (w.get(kind) or {}).items():
                if k not in known:
                    raise StudyError(f"unknown {kind[:-1] if kind == 'groups' else 'criterion'} '{k}'")
                x = _num(v)
                if x is None or x < 0:
                    raise StudyError(f"weight of '{k}' must be a number ≥ 0")
                out[kind][k] = x
        return out

    def set_weights(self, study_id: str, weights: dict) -> dict:
        d = self.dir(study_id)
        s = self.get(study_id)
        s["weights"] = self.check_weights(weights)
        s["updated_at"] = _now()
        self._write(d, "study.json", s)
        self.save_results(study_id)
        return s

    def set_values(self, study_id: str, entries: list[dict], default_source: str) -> list[dict]:
        """Upserts values; value None / empty removes the entry (back to missing). Returns the findings."""
        d = self.dir(study_id)
        s = self.get(study_id)
        cand_ids = {c["candidate_id"] for c in s["candidates"]}
        cids = {c.id for c in self.crits}
        cur = {(v["candidate_id"], v["criterion_id"]): v for v in self.values(study_id)}
        findings: list[dict] = []
        for e in entries:
            cand, crit = str(e.get("candidate_id") or ""), str(e.get("criterion_id") or "")
            if cand not in cand_ids or crit not in cids:
                raise StudyError(f"unknown candidate '{cand}' or criterion '{crit}'")
            raw = e.get("value")
            if raw is None or (isinstance(raw, str) and not raw.strip()):
                cur.pop((cand, crit), None)
                continue
            x = _num(raw)
            if x is None:
                findings.append(dict(severity="warning", candidate_id=cand, criterion_id=crit,
                                     message=f"value '{raw}' is not a number: left missing"))
                continue
            cur[(cand, crit)] = dict(candidate_id=cand, criterion_id=crit, value=x,
                                     source=str(e.get("source") or default_source),
                                     comment=str(e.get("comment") or ""), updated_at=_now())
        self._write(d, "values.json", sorted(cur.values(), key=lambda v: (v["candidate_id"], v["criterion_id"])))
        s["updated_at"] = _now()
        self._write(d, "study.json", s)
        self.save_results(study_id)
        return findings

    # ---- scoring
    def compute(self, study_id: str, weights: dict | None = None, cost_view: pd.DataFrame | None = None) -> dict:
        """Scorecard + robustness of a study (with `weights` overriding the saved ones, e.g. live in a workshop)."""
        s = self.get(study_id)
        w = self.check_weights(weights) if weights is not None else s.get("weights") or {}
        return compute_study(s, self.values(study_id), self.cfg, self.groups, self.crits, w, cost_view)

    def save_results(self, study_id: str) -> None:
        d = self.dir(study_id)
        self._write(d, "results.json", self.compute(study_id) | dict(computed_at=_now()))


def compute_study(study: dict, values: list[dict], cfg: dict, groups: list[fs.Group], crits: list[fs.Criterion],
                  weights: dict, cost_view: pd.DataFrame | None = None) -> dict:
    from backend.api.store import records

    ids = [c["candidate_id"] for c in study["candidates"]]
    df = pd.DataFrame(np.nan, index=pd.Index(ids, name="candidate_id"), columns=[c.id for c in crits])
    for v in values:
        if v["candidate_id"] in df.index and v["criterion_id"] in df.columns:
            df.at[v["candidate_id"], v["criterion_id"]] = float(v["value"])
    nss, cov_min = float(cfg.get("no_spread_score", 50)), float(cfg.get("min_coverage", 0.6))
    gw, cw = weights.get("groups") or {}, weights.get("criteria") or {}
    sc = fs.score(df, groups, crits, gw, cw, nss, cov_min)
    rc = cfg.get("robustness") or {}
    rb = fs.robustness(df, groups, crits, gw, cw, int(rc.get("draws", 500)), float(rc.get("perturbation", 0.25)),
                       int(rc.get("seed", 42)), nss, float(rc.get("flip_step", 0.01)))
    names = {c["candidate_id"]: c["name"] for c in study["candidates"]}
    cand = sc.candidates.assign(name=lambda x: x.candidate_id.map(names))
    rob = rb["draws"].assign(name=lambda x: x.candidate_id.map(names))
    flips = rb["flips"].assign(new_winner_name=lambda x: x.new_winner.map(names))
    scores = sc.scores.reset_index().melt(id_vars="candidate_id", var_name="criterion_id", value_name="score")
    return dict(
        study_id=study["study_id"],
        weights=dict(groups={g.id: float(gw.get(g.id, g.weight)) for g in groups},
                     criteria={c.id: float(cw.get(c.id, c.weight)) for c in crits}),
        criteria=records(sc.weights), groups=records(sc.group_weights), scorecard=records(cand),
        scores=records(scores), robustness=records(rob), flips=records(flips), missing=records(sc.missing),
        robustness_settings=dict(draws=int(rc.get("draws", 500)), perturbation=float(rc.get("perturbation", 0.25)),
                                 seed=int(rc.get("seed", 42))),
        cost_view=records(cost_view) if cost_view is not None else [],
    )


# --------------------------------------------------------------------------- #
# Cost view (from the generic benchmark database) — shown alongside, never in the score
# --------------------------------------------------------------------------- #
COST_COLUMNS = ("operator_cost_per_fte", "technician_cost_per_fte", "electricity_per_mwh", "gas_per_mwh",
                "land_per_m2", "country_cost_index")


def cost_view(study: dict, bench) -> pd.DataFrame:
    """Benchmark cost indicators of each candidate's country (location override for labour when the candidate comes
    from a benchmark location). Missing benchmark → empty cells (never filled)."""
    cols = ["candidate_id", "name", "country", *COST_COLUMNS, "benchmark_source"]
    if bench is None:
        return pd.DataFrame(columns=cols)
    lab, en, re_ = bench["labour"], bench["energy"], bench["real_estate"]
    rows = []
    for c in study["candidates"]:
        r: dict[str, Any] = dict(candidate_id=c["candidate_id"], name=c["name"], country=c["country"])
        lr = lab[lab.location_id.eq(c.get("location_id")).fillna(False).astype(bool)] if c.get("location_id") else lab.iloc[0:0]
        if lr.empty:
            lr = lab[lab.country.eq(c["country"]).fillna(False).astype(bool) & lab.location_id.isna()]
        er = en[en.country.eq(c["country"]).fillna(False).astype(bool)]
        rr = re_[re_.country.eq(c["country"]).fillna(False).astype(bool)]
        srcs = set()
        for t, fields in ((lr, ("operator_cost_per_fte", "technician_cost_per_fte")),
                          (er, ("electricity_per_mwh", "gas_per_mwh")), (rr, ("land_per_m2", "country_cost_index"))):
            for f in fields:
                r[f] = float(t[f].iloc[0]) if len(t) and pd.notna(t[f].iloc[0]) else None
            if len(t):
                srcs.add(str(t.source.iloc[0]))
        r["benchmark_source"] = "; ".join(sorted(srcs))
        rows.append(r)
    return pd.DataFrame(rows, columns=cols)


# --------------------------------------------------------------------------- #
# Values template (Excel): one row per candidate, one column per criterion
# --------------------------------------------------------------------------- #
HEAD_FILL = PatternFill("solid", fgColor="A32020")
CAND_FILL = PatternFill("solid", fgColor="464646")
NOTE = Font(name="Arial", size=9, italic=True, color="767676")


def write_template(study: dict, values: list[dict], crits: list[fs.Criterion], groups: list[fs.Group]) -> bytes:
    """Sheet `values`: row 1 = field ids (do not rename), row 2 = unit, row 3 = label, data from row 4 (existing
    values pre-filled). Sheet `criteria`: definitions, units, direction, scoring. Rows without a candidate_id but
    with name, country, lat and lon are imported as new candidates."""
    wb = Workbook()
    ws = wb.active
    ws.title = TEMPLATE_SHEET
    cols = [*CANDIDATE_FIELDS, *[c.id for c in crits], "source", "comment"]
    unit = {c.id: c.unit for c in crits} | dict(lat="decimal degrees", lon="decimal degrees", country="ISO2")
    label = {c.id: c.label for c in crits} | dict(candidate_id="Candidate id (empty = new candidate)", name="Name",
                                                   country="Country", region="Region / zone", lat="Latitude",
                                                   lon="Longitude", source="Source of the row's values",
                                                   comment="Comment")
    defs = {c.id: c.definition for c in crits}
    for j, col in enumerate(cols, start=1):
        h = ws.cell(1, j, col)
        h.font = Font(name="Arial", size=10, bold=True, color="FFFFFF")
        h.fill = HEAD_FILL if col in defs else CAND_FILL
        if defs.get(col):
            h.comment = Comment(defs[col], "template")
        ws.cell(2, j, unit.get(col, "")).font = NOTE
        ws.cell(3, j, label.get(col, "")).font = NOTE
        ws.column_dimensions[get_column_letter(j)].width = max(12, min(30, len(col) + 4))
    vals = {(v["candidate_id"], v["criterion_id"]): v for v in values}
    for i, c in enumerate(study["candidates"], start=4):
        srcs = sorted({v["source"] for (k, _), v in vals.items() if k == c["candidate_id"]})
        row = [c.get(f) for f in CANDIDATE_FIELDS] + [vals.get((c["candidate_id"], cr.id), {}).get("value")
                                                      for cr in crits] + ["; ".join(srcs), ""]
        for j, v in enumerate(row, start=1):
            if v is not None:
                ws.cell(i, j, v)
    ws.freeze_panes = "G4"
    sh = wb.create_sheet(CRITERIA_SHEET)
    glabel = {g.id: g.label for g in groups}
    heads = ["criterion_id", "group", "label", "unit", "direction", "scoring", "thresholds", "definition"]
    for j, h in enumerate(heads, start=1):
        x = sh.cell(1, j, h)
        x.font, x.fill = Font(name="Arial", size=10, bold=True, color="FFFFFF"), HEAD_FILL
    for i, c in enumerate(crits, start=2):
        for j, v in enumerate([c.id, glabel.get(c.group, c.group), c.label, c.unit, c.direction.replace("_", " "),
                               c.scoring, "; ".join(f"{a:g} → {b:g}" for a, b in c.thresholds), c.definition], start=1):
            sh.cell(i, j, v)
    for j, w in enumerate((26, 18, 34, 30, 18, 12, 30, 90), start=1):
        sh.column_dimensions[get_column_letter(j)].width = w
    sh.cell(len(crits) + 3, 1, "Missing values stay missing: leave the cell empty when the value is not known.").font = NOTE
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def read_template(content: bytes, crits: list[fs.Criterion]) -> tuple[list[dict], list[dict], list[dict]]:
    """(value entries for known candidates, new candidates with their values, findings)."""
    try:
        wb = load_workbook(io.BytesIO(content), data_only=True, read_only=True)
    except Exception as e:  # noqa: BLE001 — any unreadable file
        raise StudyError(f"not a readable Excel file ({e.__class__.__name__})") from e
    if TEMPLATE_SHEET not in wb.sheetnames:
        raise StudyError(f"sheet '{TEMPLATE_SHEET}' not found: use the template of the study")
    rows = list(wb[TEMPLATE_SHEET].iter_rows(values_only=True))
    if not rows:
        raise StudyError("empty sheet")
    head = [str(h).strip() if h is not None else "" for h in rows[0]]
    if "candidate_id" not in head:
        raise StudyError("column 'candidate_id' not found in row 1")
    cids = {c.id for c in crits}
    known = set(CANDIDATE_FIELDS) | cids | {"source", "comment", ""}
    findings = [dict(severity="info", candidate_id="", criterion_id=h, message=f"unknown column '{h}' ignored")
                for h in head if h not in known]
    entries, new = [], []
    for r in rows[3:]:
        rec = {h: v for h, v in zip(head, r, strict=False) if h}
        if all(v is None or (isinstance(v, str) and not v.strip()) for v in rec.values()):
            continue
        src = str(rec.get("source") or "").strip() or "values template (Excel import)"
        com = str(rec.get("comment") or "").strip()
        vals = [dict(criterion_id=k, value=rec.get(k), source=src, comment=com) for k in head if k in cids
                and rec.get(k) is not None and not (isinstance(rec.get(k), str) and not str(rec.get(k)).strip())]
        cid = str(rec.get("candidate_id") or "").strip()
        if cid:
            entries += [dict(candidate_id=cid, **v) for v in vals]
        else:
            new.append(dict(candidate={f: rec.get(f) for f in CANDIDATE_FIELDS if f != "candidate_id"} | dict(origin="import"),
                            values=vals))
    return entries, new, findings


def import_template(store: StudyStore, study_id: str, content: bytes) -> dict:
    """Applies an uploaded template: values of known candidates, new candidates (rows without id)."""
    entries, new, findings = read_template(content, store.crits)
    s = store.get(study_id)
    ids = {c["candidate_id"] for c in s["candidates"]}
    unknown = sorted({e["candidate_id"] for e in entries} - ids)
    for u in unknown:
        findings.append(dict(severity="warning", candidate_id=u, criterion_id="",
                             message=f"candidate '{u}' is not in the study: row ignored"))
    entries = [e for e in entries if e["candidate_id"] in ids]
    added = 0
    if new:
        before = {c["candidate_id"] for c in s["candidates"]}
        store.set_candidates(study_id, s["candidates"] + [n["candidate"] for n in new])
        after = store.get(study_id)["candidates"]
        fresh = [c["candidate_id"] for c in after if c["candidate_id"] not in before]
        for cid, n in zip(fresh, new, strict=True):
            entries += [dict(candidate_id=cid, **v) for v in n["values"]]
        added = len(fresh)
    findings += store.set_values(study_id, entries, "values template (Excel import)")
    return dict(values=len(entries), candidates_added=added, findings=findings)


# --------------------------------------------------------------------------- #
# Excel export of a study (Strategy& look)
# --------------------------------------------------------------------------- #
def export_study(study: dict, values: list[dict], result: dict, crits: list[fs.Criterion],
                 groups: list[fs.Group]) -> bytes:
    from backend.reporting.xlsx_style import style_table, title_block

    gl = {g.id: g.label for g in groups}
    cand = {c["candidate_id"]: c for c in study["candidates"]}
    sc = pd.DataFrame(result["scorecard"])
    score_cols = ["rank", "candidate_id", "name", "total_score", "coverage", "low_coverage", "n_missing"]
    if len(sc):
        sc["country"] = sc.candidate_id.map(lambda x: cand[x]["country"])
        for g in groups:
            sc = sc.rename(columns={f"score_{g.id}": f"{gl[g.id]} score", f"contrib_{g.id}": f"{gl[g.id]} contribution"})
        score_cols = [c for c in score_cols if c in sc] + ["country"] + \
            [f"{gl[g.id]} {k}" for g in groups for k in ("score", "contribution")]
        sc = sc[score_cols]
    crit_label = {c.id: c.label for c in crits}
    vals = pd.DataFrame([dict(candidate_id=v["candidate_id"], name=cand.get(v["candidate_id"], {}).get("name"),
                              criterion=crit_label.get(v["criterion_id"], v["criterion_id"]),
                              criterion_id=v["criterion_id"], value=v["value"], source=v["source"],
                              comment=v.get("comment", ""), updated_at=v.get("updated_at")) for v in values])
    wide = pd.DataFrame([dict(candidate_id=c["candidate_id"], name=c["name"], country=c["country"],
                              region=c.get("region"), lat=c["lat"], lon=c["lon"], origin=c.get("origin"))
                         for c in study["candidates"]])
    sheets = {
        "SCORECARD": sc,
        "WEIGHTS": pd.DataFrame(result["criteria"]).assign(group=lambda x: x.group_id.map(gl))
        [["group", "criterion_id", "label", "unit", "direction", "scoring", "weight_input", "effective_weight"]],
        "GROUP_WEIGHTS": pd.DataFrame(result["groups"]),
        "CANDIDATES": wide,
        "VALUES": vals,
        "SCORES": pd.DataFrame(result["scores"]).assign(criterion=lambda x: x.criterion_id.map(crit_label))
        if result["scores"] else pd.DataFrame(),
        "ROBUSTNESS": pd.DataFrame(result["robustness"]),
        "WINNER_FLIPS": pd.DataFrame(result["flips"]),
        "TO_COLLECT": pd.DataFrame(result["missing"]),
        "COST_VIEW": pd.DataFrame(result.get("cost_view") or []),
    }
    rs = result.get("robustness_settings", {})
    subtitle = {
        "SCORECARD": "Weighted score 0–100 on the criteria with a value; coverage = share of the weight with a value",
        "ROBUSTNESS": f"{rs.get('draws')} draws, weights ×U(1±{rs.get('perturbation')}), seed {rs.get('seed')}",
        "WINNER_FLIPS": "Share of the total weight at which the winner changes (others scaled proportionally)",
        "TO_COLLECT": "Missing values (never filled by the tool)",
        "COST_VIEW": "Cost view (from benchmarks) — generic benchmark database, NOT part of the score",
    }
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as xw:
        for name, df in sheets.items():
            (df if len(df.columns) else pd.DataFrame(dict(note=["no data"]))).to_excel(
                xw, sheet_name=name, index=False, startrow=3)
            ws = xw.sheets[name]
            title_block(ws, f"{study['label']} — {name.replace('_', ' ').lower()}",
                        subtitle.get(name, f"Greenfield focus region: {study['region']} · study {study['study_id']}"))
            style_table(ws, header_row=4)
    return buf.getvalue()
