"""Dashboard API — AI-assisted import of benchmark and greenfield-focus data in any format (rule A23, validated 2026-12-22).

    POST /api/import-assist/upload    multipart {file, target, study_id?} → staged file, headers, matching recipes
    POST /api/import-assist/suggest   {upload_id, target, study_id?}       → mapping proposed by the LLM + preview
    POST /api/import-assist/preview   {upload_id, target, study_id?, mapping | recipe} → preview (no LLM)
    POST /api/import-assist/accept    {upload_id, target, study_id?, mapping, author, overwrite, confidence,
                                       recipe_name?} → writes; optional recipe saved in config/import_recipes/
    GET  /api/import-assist/recipes?target=...

Only `suggest` calls the LLM (503 when the assistant is off). Values are always read and converted by our code.
Uploaded files wait in <data>/imports/<upload_id>/ (config/ai_assistant.yaml: import.staging_dir).
"""
from __future__ import annotations

import re
import uuid
from datetime import datetime
from pathlib import Path
from typing import Annotated

import pandas as pd
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from pydantic import BaseModel, Field

from backend.chatbot import import_assist as ia
from backend.chatbot.assist_common import load_cfg
from backend.chatbot.client import LLMError
from backend.chatbot.config import load_settings
from backend.chatbot.mapping_assist import preview_file
from backend.chatbot.translator import ProposalError
from backend.ingestion import normalize as nz
from backend.location import benchmarks as bm
from backend.location import greenfield_focus as gf
from backend.paths import display

from . import notifications
from .store import Paths, Store, clean

_UID = re.compile(r"^[0-9]{8}_[0-9]{6}_[0-9a-f]{6}$")


class TargetIn(BaseModel):
    upload_id: str
    target: str
    study_id: str | None = None


class PreviewIn(TargetIn):
    mapping: list[dict] | None = None
    recipe: str | None = None


class AcceptIn(TargetIn):
    mapping: list[dict]
    author: str
    overwrite: list[str] = Field(default_factory=list)     # ids of conflict cells the consultant ticked
    confidence: str | None = None
    recipe_name: str | None = None


def register(app: FastAPI, paths: Paths, store: Store) -> None:
    root = paths.root
    countries_path = root / "config" / "reference" / "countries.csv"

    def cfg() -> dict:
        return load_cfg(root).get("import", {})

    def staging() -> Path:
        return paths.resolve(cfg().get("staging_dir", "data/imports"))

    def recipes_dir() -> Path:
        return paths.resolve(cfg().get("recipes_dir", "config/import_recipes"))

    def bench_cfg() -> dict:
        return bm.load_config(root / "config" / "benchmarks.yaml")

    def bench_path() -> Path:
        return paths.resolve(bench_cfg().get("path", "data/benchmarks/benchmarks.xlsx"))

    def studies() -> gf.StudyStore:
        c = gf.load_config(root / "config" / "greenfield_focus.yaml")
        return gf.StudyStore(gf.studies_dir(c, paths.data), c, countries_path)

    def staged(upload_id: str) -> Path:
        d = staging() / upload_id
        files = [f for f in d.iterdir() if f.is_file()] if _UID.match(upload_id) and d.is_dir() else []
        if not files:
            raise HTTPException(404, f"upload {upload_id} not found — upload the file again")
        return files[0]

    def target(kind: str, study_id: str | None) -> ia.Target:
        ctry = pd.read_csv(countries_path, keep_default_na=False)
        aliases = (nz.load_vocabulary(root / "config" / "reference" / "vocabulary.yaml") or {}).get("country_aliases")
        if kind == "benchmarks":
            return ia.Target(kind, ctry, aliases, bench_raw=ia.read_bench_raw(bench_path()))
        if kind == "greenfield_focus":
            if not study_id:
                raise HTTPException(422, "study_id is required for a greenfield focus import")
            st = studies()
            try:
                s = st.get(study_id)
                vals = st.values(study_id)
            except KeyError as e:
                raise HTTPException(404, f"study {study_id} not found") from e
            return ia.Target(kind, ctry, aliases, study=s | {"_values": vals}, crits=st.crits)
        raise HTTPException(422, f"target must be one of {', '.join(ia.TARGETS)}")

    def call(fn):
        try:
            return clean(fn())
        except ProposalError as e:
            raise HTTPException(422, str(e) + (f" — {'; '.join(e.errors)}" if e.errors else "")) from e
        except LLMError as e:
            raise HTTPException(502, f"AI assistant: {e}") from e

    @app.get("/api/import-assist/recipes")
    def recipes(target: str | None = None):
        return clean(ia.list_recipes(recipes_dir(), target))

    @app.post("/api/import-assist/upload", status_code=201)
    async def upload(file: Annotated[UploadFile, File()], target_kind: Annotated[str, Form(alias="target")],
                     study_id: Annotated[str | None, Form()] = None):
        name = Path(file.filename or "").name
        if not re.search(r"\.(xlsx|csv)$", name, re.I):
            raise HTTPException(422, "an .xlsx or .csv file is expected")
        limit = int(cfg().get("max_upload_mb", 20)) * 1024 * 1024
        content = await file.read(limit + 1)
        if len(content) > limit:
            raise HTTPException(413, f"file larger than {limit // (1024 * 1024)} MB")
        target(target_kind, study_id)                       # checks the target / study first
        uid = f"{datetime.now():%Y%m%d_%H%M%S}_{uuid.uuid4().hex[:6]}"
        d = staging() / uid
        d.mkdir(parents=True, exist_ok=True)
        f = d / re.sub(r"[^A-Za-z0-9_. -]+", "_", name)
        f.write_bytes(content)
        try:
            pv = preview_file(f, ia.view_cfg(cfg()))
        except Exception as e:  # noqa: BLE001 — any unreadable file
            raise HTTPException(422, f"not a readable .xlsx / .csv file ({e.__class__.__name__})") from e
        fits = [dict(id=r["id"], name=r["name"], created_by=r["created_by"], created_at=r["created_at"])
                for r in ia.list_recipes(recipes_dir(), target_kind) if ia.recipe_fits(r, pv)]
        return clean(dict(upload_id=uid, file=pv["file"], target=target_kind, staged=display(f, root, paths.data),
                          sheets=[dict(name=s["name"], header_row=s["header_row"], headers=s["headers"])
                                  for s in pv["sheets"]], recipes=fits,
                          assistant=load_settings(root).public()))

    @app.post("/api/import-assist/suggest")
    def suggest(body: TargetIn):
        settings = load_settings(root)
        problem = settings.problem()
        if problem:
            raise HTTPException(503, problem)
        f = staged(body.upload_id)
        tg = target(body.target, body.study_id)
        return call(lambda: ia.suggest(f, tg, settings, cfg()))

    def _mapping(body: PreviewIn) -> list[dict]:
        if body.mapping:
            return body.mapping
        if body.recipe:
            hit = [r for r in ia.list_recipes(recipes_dir(), body.target) if r["id"] == body.recipe]
            if not hit:
                raise HTTPException(404, f"recipe {body.recipe} not found")
            return hit[0]["mapping"]
        raise HTTPException(422, "give a mapping or a recipe")

    @app.post("/api/import-assist/preview")
    def preview(body: PreviewIn):
        f = staged(body.upload_id)
        tg = target(body.target, body.study_id)
        mapping = _mapping(body)

        def run():
            pv, entries = ia.check_mapping(f, tg, mapping, cfg())
            return dict(file=pv["file"], target=body.target, mapping=entries,
                        preview=ia.build_preview(f, pv, entries, tg, ia.units(cfg())))
        return call(run)

    @app.post("/api/import-assist/accept", status_code=201)
    def accept(body: AcceptIn):
        if not body.author.strip():
            raise HTTPException(422, "author is required")
        f = staged(body.upload_id)
        tg = target(body.target, body.study_id)
        c = cfg()
        levels = bench_cfg().get("confidence_levels", ["high", "medium", "low"])
        level = (body.confidence or c.get("default_confidence", "medium")).lower()
        if level not in levels:
            raise HTTPException(422, f"confidence must be one of {', '.join(levels)}")

        def run():
            pv, entries = ia.check_mapping(f, tg, body.mapping, c)
            prev = ia.build_preview(f, pv, entries, tg, ia.units(c))
            tick = set(body.overwrite)
            write = [x for x in prev["cells"] if x["status"] in ("new_row", "fill")
                     or (x["status"] == "conflict" and x["id"] in tick)]
            kept = [x["id"] for x in prev["cells"] if x["status"] == "conflict" and x["id"] not in tick]
            tag = ia.source_tag(pv["file"], body.author)
            model = load_settings(root).model if load_settings(root).enabled else ""
            out: dict = dict(written=len(write), conflicts_kept=kept, source=tag,
                             currency_mismatch=[x["id"] for x in prev["cells"] if x["status"] == "currency_mismatch"],
                             unresolved=prev["unresolved"], findings=prev["findings"])
            if not write:
                raise ProposalError("nothing to write: every value is already there (or a conflict not ticked)")
            if body.target == "benchmarks":
                p = bench_path()
                b = ia.backup(p)
                out |= ia.merge_benchmarks(p, write, tag, level)
                res = bm.load_benchmarks(p, bench_cfg(), countries_path=countries_path)
                out |= dict(backup=display(b, root, paths.data) if b else None, workbook=display(p, root, paths.data),
                            status=res.status, findings_by_severity=bm.summary(res)["findings_by_severity"],
                            benchmark_findings=[x.__dict__ for x in res.findings][:200])
                link, what = "cog", "benchmark workbook"
            else:
                st = studies()
                entries_v = [dict(candidate_id=x["keys"]["candidate_id"], criterion_id=x["field"], value=x["value"],
                                  source=tag, comment=f"{x['sheet']} row {x['row']}"
                                  + (f" — {x['comment']}" if x.get("comment") else "")) for x in write]
                out["value_findings"] = st.set_values(str(body.study_id), entries_v, tag)
                link, what = "greenfield", f"greenfield focus study {body.study_id}"
            if body.recipe_name and body.recipe_name.strip():
                rp = ia.save_recipe(recipes_dir(), body.recipe_name, body.target, entries, body.author, pv["file"], model)
                out["recipe"] = display(rp, root, paths.data)
            notifications.log(paths.data, "import_assist", f"Data imported into the {what}",
                              f"{pv['file']}: {len(write)} value(s), accepted by {body.author.strip()}"
                              + (f" · {len(kept)} conflict(s) kept" if kept else ""), "success", link)
            return out
        return call(run)
