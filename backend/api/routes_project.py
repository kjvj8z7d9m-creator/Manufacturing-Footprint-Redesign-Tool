"""Dashboard API — Project & Data and Baseline pages (backlog steps 6 and 7).

Registered by `create_app` (one line in app.py). What these endpoints write, and nothing else:
Paths `data/...` below are under the data folder (backend/paths.py: FOOTPRINT_DATA_DIR, default <repo>/data).
- `data/raw/<file>`              client files uploaded from the dashboard (xlsx / csv, ≤ 50 MB, sanitised name,
                                 never overwritten without `overwrite=true`);
- `data/templates/Data_collection_template_blank.xlsx`  blank template generated from the data contract;
- `config/project.yaml`          `excluded_deliveries` (read by `python -m backend.ingestion.run`);
- `config/manual_corrections.csv`  consultant corrections (append-only, applied at the next ingestion, rule A21);
- `data/baselines/<id>/`         approved baseline snapshots (meta.json + consolidated.xlsx + model_review.json).
"""
from __future__ import annotations

import json
import os
import re
import shutil
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

import pandas as pd
import yaml
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel

from backend.ingestion import corrections as corr
from backend.ingestion import project as proj
from backend.ingestion.template import write_blank_template
from backend.model.network import sankey
from backend.model.schemas import TABLES
from backend.paths import display, sub

from .jobs import JobManager
from .store import Paths, Store, clean

MAX_UPLOAD_BYTES = 50 * 1024 * 1024
ALLOWED_EXTENSIONS = (".xlsx", ".csv")
SAFE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ._()\-]{0,150}$")
BLANK_TEMPLATE = "Data_collection_template_blank.xlsx"
XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
META_FIELDS = ("id", "name", "author", "approved_at", "provisional", "data_fingerprint", "checklist")


UPLOAD_FILES = File(...)
OVERWRITE_FLAG = Form(False)


class DeliveriesIn(BaseModel):
    excluded_deliveries: list[str]


class CorrectionIn(BaseModel):
    table: str
    key: str
    field: str
    value: str
    author: str
    reason: str


class Checklist(BaseModel):
    data_validated_with_client: bool = False
    map_reviewed_with_client: bool = False
    comment: str = ""


class ApprovalIn(BaseModel):
    name: str
    author: str
    checklist: Checklist


def safe_filename(name: str | None) -> str:
    """The uploaded file name, refused (never rewritten) when it is not a plain xlsx / csv file name."""
    n = (name or "").strip()
    if not n or "/" in n or "\\" in n or ".." in n or "\x00" in n or not SAFE_NAME.match(n):
        raise HTTPException(422, f"invalid file name '{name}': letters, digits, spaces and . _ - ( ) only, no folder")
    if not n.lower().endswith(ALLOWED_EXTENSIONS):
        raise HTTPException(422, f"'{n}': only {', '.join(ALLOWED_EXTENSIONS)} files are accepted")
    return n


def register(app: FastAPI, paths: Paths, store: Store, jobs: JobManager) -> None:
    root = paths.root
    project_yaml = root / "config" / "project.yaml"
    mapping_path = root / "config" / "mapping.yaml"
    baselines_dir = sub(paths.data, "baselines")

    def mapping() -> dict:
        return yaml.safe_load(mapping_path.read_text(encoding="utf-8")) or {}

    def dirs(m: dict) -> tuple[Path, Path, Path]:
        p = m.get("paths", {})
        raw = paths.resolve(p.get("raw", "data/raw"))
        tpl = paths.resolve(p.get("template", "data/templates/template.xlsx"))
        cor = paths.resolve(p.get("manual_corrections", "config/manual_corrections.csv"))
        return raw, tpl, cor

    def source_file(m: dict, src: dict) -> Path:
        p = m.get("paths", {})
        return paths.resolve(src["file"].format(raw=p.get("raw", "data/raw"), template=p.get("template", "")))

    def file_entry(f: Path) -> dict:
        st = f.stat()
        return dict(name=f.name, size_bytes=st.st_size, size_kb=round(st.st_size / 1024, 1),
                    modified=datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M"))

    # ------------------------------------------------------------------ templates
    @app.get("/api/project/templates")
    def templates():
        m = mapping()
        _, tpl, _ = dirs(m)
        d = tpl.parent
        files = sorted(f for f in d.iterdir() if f.is_file() and f.suffix.lower() == ".xlsx") if d.exists() else []
        return [dict(file_entry(f), used_by_mapping=f.resolve() == tpl.resolve(),
                     kind="blank (from the data contract)" if f.name == BLANK_TEMPLATE else "filled / partial")
                for f in files]

    @app.post("/api/project/templates/blank", status_code=201)
    def make_blank_template():
        _, tpl, _ = dirs(mapping())
        out = write_blank_template(tpl.parent / BLANK_TEMPLATE)
        return file_entry(out)

    @app.get("/api/project/templates/{fname}")
    def template_file(fname: str):
        _, tpl, _ = dirs(mapping())
        f = tpl.parent / fname
        if f.suffix.lower() != ".xlsx" or not f.is_file() or not f.resolve().is_relative_to(tpl.parent.resolve()):
            raise HTTPException(404, "template not found")
        return FileResponse(f, filename=f.name, media_type=XLSX_MIME)

    # ------------------------------------------------------------------ client files
    @app.get("/api/project/files")
    def raw_files():
        m = mapping()
        raw, _, _ = dirs(m)
        by_file: dict[Path, list[dict]] = {}
        for s in m.get("sources", []):
            by_file.setdefault(source_file(m, s).resolve(), []).append(
                dict(id=s["id"], table=s["table"], source_type=s["source_type"], delivery=s.get("delivery")))
        excluded = set(proj.excluded_deliveries(project_yaml))
        files = []
        if raw.exists():
            for f in sorted(p for p in raw.iterdir() if p.is_file() and not p.name.startswith(".")):
                srcs = by_file.get(f.resolve(), [])
                files.append(dict(file_entry(f), sources=srcs, used_by_mapping=bool(srcs),
                                  excluded=bool(srcs) and all(s["delivery"] in excluded for s in srcs)))
        missing = [dict(file=display(p, root, paths.data), sources=[s["id"] for s in srcs])
                   for p, srcs in by_file.items() if not p.exists()]
        return dict(raw_dir=display(raw, root, paths.data), raw_dir_abs=str(raw), max_upload_mb=MAX_UPLOAD_BYTES // (1024 * 1024),
                    extensions=list(ALLOWED_EXTENSIONS), files=files, missing=missing)

    @app.post("/api/project/files", status_code=201)
    async def upload(files: list[UploadFile] = UPLOAD_FILES, overwrite: bool = OVERWRITE_FLAG):
        raw, _, _ = dirs(mapping())
        raw.mkdir(parents=True, exist_ok=True)
        names = [safe_filename(f.filename) for f in files]
        if len(set(n.lower() for n in names)) != len(names):
            raise HTTPException(422, "the same file name is uploaded twice")
        existing = [n for n in names if (raw / n).exists()]
        if existing and not overwrite:
            raise HTTPException(409, f"already in {raw.name}/: {', '.join(existing)} — confirm to overwrite")
        tmp: list[tuple[Path, Path]] = []
        try:
            for up, name in zip(files, names):
                part = raw / f".upload-{uuid.uuid4().hex}.part"
                tmp.append((part, raw / name))
                size, head = 0, b""
                with part.open("wb") as out:
                    while chunk := await up.read(1024 * 1024):
                        if not head:
                            head = chunk[:8]
                        size += len(chunk)
                        if size > MAX_UPLOAD_BYTES:
                            raise HTTPException(413, f"{name}: larger than {MAX_UPLOAD_BYTES // (1024 * 1024)} MB")
                        if name.lower().endswith(".csv") and b"\x00" in chunk:
                            raise HTTPException(422, f"{name}: not a text CSV file")
                        out.write(chunk)
                if size == 0:
                    raise HTTPException(422, f"{name}: empty file")
                if name.lower().endswith(".xlsx") and not head.startswith(b"PK\x03\x04"):
                    raise HTTPException(422, f"{name}: not an Excel .xlsx file")
            for part, dest in tmp:            # every file is valid: move them all into place
                os.replace(part, dest)
        finally:
            for part, _ in tmp:
                part.unlink(missing_ok=True)
        return dict(saved=names, overwritten=existing,
                    note="Files saved. Mapped files are ingested automatically within about a minute "
                         "(auto_refresh in config/project.yaml); add a mapping entry for any new file.")

    # ------------------------------------------------------------------ deliveries
    def deliveries_view() -> dict:
        found = proj.deliveries(mapping())
        excluded = proj.excluded_deliveries(project_yaml)
        return dict(deliveries=[dict(name=d, sources=s, excluded=d in excluded) for d, s in sorted(found.items())],
                    excluded_deliveries=excluded, unknown_excluded=[d for d in excluded if d not in found],
                    note="Takes effect at the next data pipeline run. Untagged sources are always read.")

    @app.get("/api/project/deliveries")
    def get_deliveries():
        return deliveries_view()

    @app.put("/api/project/deliveries")
    def put_deliveries(body: DeliveriesIn):
        found = proj.deliveries(mapping())
        bad = [d for d in body.excluded_deliveries if d not in found]
        if bad:
            raise HTTPException(422, f"unknown delivery: {', '.join(bad)} (tags found in the mapping: "
                                     f"{', '.join(sorted(found)) or 'none'})")
        proj.save_excluded_deliveries(body.excluded_deliveries, project_yaml)
        return deliveries_view()

    # ------------------------------------------------------------------ manual corrections
    @app.get("/api/data/corrections")
    def get_corrections():
        _, _, cpath = dirs(mapping())
        df = corr.load(cpath)
        if df.empty:
            return []
        data = store.consolidated()
        lin = data.controls.get("_lineage", pd.DataFrame()) if data is not None else pd.DataFrame()
        iss = data.controls.get("_issues", pd.DataFrame()) if data is not None else pd.DataFrame()
        applied = set(lin.source_id.astype(str)) if len(lin) else set()
        failed = {}
        if len(iss):
            for _, r in iss[iss.kind == "correction_not_applied"].iterrows():
                failed[str(r.source_id)] = str(r.message)
        in_force = set(corr.latest(df).line)
        out = []
        for _, r in df.iterrows():
            sid = f"{cpath.name}:L{r.line}"
            status = ("superseded" if r.line not in in_force else "applied" if sid in applied
                      else "not_applied" if sid in failed else "pending")
            out.append(dict({c: r[c] for c in corr.COLUMNS}, line=int(r.line), status=status,
                            message=failed.get(sid, "run the data pipeline to apply it" if status == "pending" else "")))
        return list(reversed(out))

    @app.post("/api/data/corrections", status_code=201)
    def add_correction(body: CorrectionIn):
        _, _, cpath = dirs(mapping())
        data = store.consolidated()
        if data is None:
            raise HTTPException(404, "consolidated Excel not found — run the pipeline first")
        try:
            corr.check_target(body.table, body.field)
        except corr.CorrectionError as e:
            raise HTTPException(422, str(e)) from e
        spec = TABLES[body.table]
        df = data[body.table]
        keys = set(df[list(spec.key)].astype(str).agg("|".join, axis=1)) if len(df) else set()
        if body.key not in keys:
            raise HTTPException(422, f"key '{body.key}' not found in {body.table}: a correction never creates a row")
        try:
            row = corr.append(cpath, body.table, body.key, body.field, body.value, body.author, body.reason)
        except corr.CorrectionError as e:
            raise HTTPException(422, str(e)) from e
        return dict(row, note="Saved in config/manual_corrections.csv — applied at the next data pipeline run, "
                              "traced in _lineage and listed in VALIDATION_LOG (manual_correction).")

    # ------------------------------------------------------------------ baseline
    fp_cache: dict[str, Any] = {}

    def current_fingerprint() -> str | None:
        f = paths.consolidated
        if not f.exists():
            return None
        mtime = f.stat().st_mtime
        if fp_cache.get("mtime") != mtime:
            from backend.optimization.run import data_fingerprint  # late import: pulls the solver stack
            data = store.consolidated()
            fp_cache.update(mtime=mtime, fp=data_fingerprint(data) if data is not None else None)
        return fp_cache["fp"]

    def list_baselines() -> list[dict]:
        if not baselines_dir.exists():
            return []
        out = []
        for d in baselines_dir.iterdir():
            mf = d / "meta.json"
            if mf.is_file():
                try:
                    out.append(json.loads(mf.read_text(encoding="utf-8")))
                except json.JSONDecodeError:
                    continue
        return sorted(out, key=lambda m: (m.get("approved_at", ""), m.get("id", "")), reverse=True)

    def approval_status() -> dict:
        items = list_baselines()
        fp = current_fingerprint()
        latest = items[0] if items else None
        status = ("never_approved" if latest is None else
                  "approved" if fp is not None and latest.get("data_fingerprint") == fp else "data_changed_since_approval")
        return dict(status=status, latest=latest, current_fingerprint=fp)

    def review_or_404() -> dict:
        rv = store.review()
        if rv is None:
            raise HTTPException(404, "model review not found — run the pipeline first")
        return rv

    @app.get("/api/baseline")
    def baseline():
        rv = review_or_404()
        by_site = rv.get("baseline_by_site", [])
        totals = rv.get("baseline_totals", [])
        vol = sum(s.get("volume_bottles") or 0 for s in by_site)
        cap = sum(s.get("capacity_bottles") or 0 for s in by_site)
        generated = next((r.get("result") for r in rv.get("readiness", []) if r.get("check") == "Generated on"), None)
        kpis = dict(total_cost_eur=next((t["eur_known_sites"] for t in totals if t["component"] == "TOTAL"), None),
                    volume_bottles=vol, bottling_sites=len(by_site),
                    sites_with_volume=sum(1 for s in by_site if (s.get("volume_bottles") or 0) > 0),
                    lines=sum(int(s.get("lines") or 0) for s in by_site),
                    utilisation=vol / cap if cap else None,
                    cost_per_bottle_eur=(next((t["eur_known_sites"] for t in totals if t["component"] == "TOTAL"), 0)
                                         / vol) if vol else None)
        net = rv.get("baseline_network")
        return clean(dict(ready=rv.get("ready"), quality_status=rv.get("quality_status"), generated_at=generated,
                          kpis=kpis, totals=totals, by_site=by_site, network=net,
                          network_missing=net is None, fg_flows=rv.get("baseline_fg_flows", []),
                          approval=approval_status()))

    @app.get("/api/baseline/sankey")
    def baseline_sankey(category: str = "", site: str = "", flow_type: str = "all", dc_level: str = "dc"):
        net = review_or_404().get("baseline_network")
        if net is None:
            raise HTTPException(404, "baseline network not in the model review — run the pipeline again")
        try:
            return clean(sankey(net, category, site, flow_type, dc_level))
        except ValueError as e:
            raise HTTPException(422, str(e)) from e

    @app.get("/api/baselines")
    def baselines():
        fp = current_fingerprint()
        return [dict(m, matches_current_data=fp is not None and m.get("data_fingerprint") == fp)
                for m in list_baselines()]

    @app.post("/api/baseline/approve", status_code=201)
    def approve(body: ApprovalIn):
        name, author = body.name.strip(), body.author.strip()
        if not name or not author:
            raise HTTPException(422, "name and author are required")
        if not (body.checklist.data_validated_with_client and body.checklist.map_reviewed_with_client):
            raise HTTPException(422, "tick both checklist items (data validated with the client, map reviewed "
                                     "with the client) before approving")
        if jobs.running() is not None:
            raise HTTPException(409, "a job is running — wait until it ends before approving")
        xlsx, review = paths.consolidated, paths.model_review
        if not xlsx.exists() or not review.exists():
            raise HTTPException(404, "consolidated Excel or model review not found — run the pipeline first")
        if review.stat().st_mtime < xlsx.stat().st_mtime:
            raise HTTPException(409, "the model review is older than the consolidated data — run the pipeline again")
        rv = review_or_404()
        fp = current_fingerprint()
        now = datetime.now()
        bid = now.strftime("BL-%Y%m%d-%H%M%S")
        base_id, i = bid, 2
        while (baselines_dir / bid).exists():
            bid, i = f"{base_id}-{i}", i + 1
        d = baselines_dir / bid
        d.mkdir(parents=True)
        shutil.copy2(xlsx, d / "consolidated.xlsx")
        shutil.copy2(review, d / "model_review.json")
        totals = rv.get("baseline_totals", [])
        meta = dict(id=bid, name=name, author=author, approved_at=now.isoformat(timespec="seconds"),
                    provisional=not bool(rv.get("ready")), data_fingerprint=fp,
                    checklist=body.checklist.model_dump(),
                    quality_status=rv.get("quality_status"),
                    total_cost_eur=next((t["eur_known_sites"] for t in totals if t["component"] == "TOTAL"), None),
                    volume_bottles=sum(s.get("volume_bottles") or 0 for s in rv.get("baseline_by_site", [])),
                    files=["consolidated.xlsx", "model_review.json"])
        (d / "meta.json").write_text(json.dumps(clean(meta), ensure_ascii=False, indent=1), encoding="utf-8")
        return clean(meta)
