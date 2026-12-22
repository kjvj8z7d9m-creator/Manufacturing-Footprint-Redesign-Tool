"""Dashboard API — Greenfield focus region (option): candidate studies scored on non-financial criteria.

Registered by backend/api/app.py. Studies live in <data>/greenfield_focus/<study_id>/ (backend/location/
greenfield_focus.py). Unlike the pipeline pages, this page writes its own study files (candidates, weights,
values): they are the consultant's inputs to the study, not client data of the consolidated Excel.
"""
from __future__ import annotations

import re
from typing import Any

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field

from backend.location import benchmarks as bm
from backend.location import greenfield_focus as gf
from backend.paths import display

from .store import Paths, Store, clean

XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
MAX_UPLOAD = 10 * 1024 * 1024
UPLOAD = File(...)


class CandidateIn(BaseModel):
    candidate_id: str | None = None
    name: str = ""
    country: str = ""
    region: str = ""
    lat: float | None = None
    lon: float | None = None
    origin: str = "manual"
    run_id: str | None = None
    location_id: str | None = None
    note: str = ""


class StudyIn(BaseModel):
    label: str
    region: str = ""
    from_run: str | None = None              # run id of the scenario library: its opened greenfields
    site_ids: list[str] | None = None        # optional subset of the run's greenfield sites
    candidates: list[CandidateIn] = Field(default_factory=list)


class StudyPatch(BaseModel):
    label: str | None = None
    region: str | None = None


class WeightsIn(BaseModel):
    groups: dict[str, float] = Field(default_factory=dict)
    criteria: dict[str, float] = Field(default_factory=dict)


class ValueIn(BaseModel):
    candidate_id: str
    criterion_id: str
    value: Any = None                        # None / "" → back to missing
    source: str = ""
    comment: str = ""


class ComputeIn(BaseModel):
    weights: WeightsIn | None = None


def _fname(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", s).strip("_") or "study"


def register(app: FastAPI, paths: Paths, store: Store) -> None:
    cfg_path = paths.root / "config" / "greenfield_focus.yaml"
    countries_path = paths.root / "config" / "reference" / "countries.csv"

    def studies() -> gf.StudyStore:
        cfg = gf.load_config(cfg_path)
        return gf.StudyStore(gf.studies_dir(cfg, paths.data), cfg, countries_path)

    def bench():
        bcfg = bm.load_config(paths.root / "config" / "benchmarks.yaml")
        p = paths.resolve(bcfg.get("path", "data/benchmarks/benchmarks.xlsx"))
        try:
            return store._cached("benchmarks", p, lambda x: bm.load_benchmarks(x, bcfg, countries_path=countries_path))
        except Exception:  # noqa: BLE001 — the cost view is optional: an unreadable workbook only hides it
            return None

    def full(st: gf.StudyStore, sid: str, weights: dict | None = None) -> dict:
        try:
            s = st.get(sid)
            cv = gf.cost_view(s, bench())
            res = st.compute(sid, weights, cv)
        except KeyError as e:
            raise HTTPException(404, f"study {sid} not found") from e
        except gf.StudyError as e:
            raise HTTPException(422, str(e)) from e
        return clean(dict(study=s, values=st.values(sid), result=res))

    def guard(fn, *a, **k):
        try:
            return fn(*a, **k)
        except KeyError as e:
            raise HTTPException(404, f"study {e.args[0] if e.args else ''} not found") from e
        except gf.StudyError as e:
            raise HTTPException(422, str(e)) from e

    @app.get("/api/greenfield-focus/config")
    def focus_config():
        st = studies()
        return clean(dict(groups=[g.__dict__ for g in st.groups],
                          criteria=[{**c.__dict__, "thresholds": [list(t) for t in c.thresholds]} for c in st.crits],
                          robustness=st.cfg.get("robustness", {}), min_coverage=st.cfg.get("min_coverage"),
                          max_candidates=st.cfg.get("max_candidates"),
                          studies_dir=display(st.root, paths.root, paths.data), studies_dir_abs=str(st.root.resolve())))

    @app.get("/api/greenfield-focus/runs")
    def focus_runs():
        return clean(gf.run_greenfields(paths.scenarios_dir))

    @app.get("/api/greenfield-focus/studies")
    def list_studies():
        return clean(studies().all())

    @app.post("/api/greenfield-focus/studies", status_code=201)
    def create_study(body: StudyIn):
        st = studies()
        cands = [c.model_dump() for c in body.candidates]
        region = body.region
        if body.from_run:
            run_c = guard(gf.candidates_from_run, paths.scenarios_dir, body.from_run, body.site_ids)
            cands = run_c + cands
            region = region or (run_c[0].get("region") or "")
        s = guard(st.create, body.label, region, cands, source_run_id=body.from_run)
        return full(st, s["study_id"])

    @app.get("/api/greenfield-focus/studies/{sid}")
    def get_study(sid: str):
        return full(studies(), sid)

    @app.patch("/api/greenfield-focus/studies/{sid}")
    def patch_study(sid: str, body: StudyPatch):
        st = studies()
        guard(st.update, sid, body.label, body.region)
        return full(st, sid)

    @app.put("/api/greenfield-focus/studies/{sid}/candidates")
    def put_candidates(sid: str, body: list[CandidateIn]):
        st = studies()
        guard(st.set_candidates, sid, [c.model_dump() for c in body])
        return full(st, sid)

    @app.put("/api/greenfield-focus/studies/{sid}/weights")
    def put_weights(sid: str, body: WeightsIn):
        st = studies()
        guard(st.set_weights, sid, body.model_dump())
        return full(st, sid)

    @app.patch("/api/greenfield-focus/studies/{sid}/values")
    def patch_values(sid: str, body: list[ValueIn]):
        st = studies()
        findings = guard(st.set_values, sid, [v.model_dump() for v in body], "manual entry (dashboard)")
        return full(st, sid) | dict(findings=findings)

    @app.post("/api/greenfield-focus/studies/{sid}/compute")
    def compute(sid: str, body: ComputeIn):
        """Live recompute (workshop): weights in the body are NOT saved (PUT .../weights saves them)."""
        out = full(studies(), sid, body.weights.model_dump() if body.weights else None)
        return dict(result=out["result"])

    @app.get("/api/greenfield-focus/studies/{sid}/template")
    def template(sid: str):
        st = studies()
        s = guard(st.get, sid)
        content = gf.write_template(s, st.values(sid), st.crits, st.groups)
        return Response(content, media_type=XLSX_MIME,
                        headers={"Content-Disposition": f'attachment; filename="{_fname(sid)}_values.xlsx"'})

    @app.post("/api/greenfield-focus/studies/{sid}/values")
    async def upload_values(sid: str, file: UploadFile = UPLOAD):
        content = await file.read(MAX_UPLOAD + 1)
        if len(content) > MAX_UPLOAD:
            raise HTTPException(413, "file larger than 10 MB")
        st = studies()
        rep = guard(gf.import_template, st, sid, content)
        return full(st, sid) | dict(import_report=rep)

    @app.get("/api/greenfield-focus/studies/{sid}/export")
    def export(sid: str):
        st = studies()
        out = full(st, sid)
        content = gf.export_study(out["study"], out["values"], out["result"], st.crits, st.groups)
        return Response(content, media_type=XLSX_MIME,
                        headers={"Content-Disposition": f'attachment; filename="{_fname(sid)}_greenfield_focus.xlsx"'})
