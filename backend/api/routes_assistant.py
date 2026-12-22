"""Optional AI assistant (P6): proposals only, every one accepted or rejected by a human.

    GET  /api/assistant/status               {enabled, provider, model, message} — never the key
    POST /api/assistant/propose-constraint   {text} → proposal + preview of its effect (nothing is saved)

Ingestion (rule A22, validated 2026-12-22) — the suggest-* endpoints write nothing; the accept-* endpoints are the
consultant's explicit act (author required) and reuse the existing writers:
    POST /api/assistant/suggest-mapping      {file}       → mapping entries for a raw file not in mapping.yaml
    POST /api/assistant/accept-mapping       {file, sources, author}       → appended to config/mapping.yaml
    POST /api/assistant/suggest-labels       {item_ids}   → best target per unrecognised label, or no match
    POST /api/assistant/accept-label         {item_id, target, author, reason} → site_aliases.csv / vocabulary.yaml
    POST /api/assistant/suggest-estimate     {item_id}    → method + peers chosen by the LLM, value computed here
    POST /api/assistant/accept-estimate      {item_id, method, peers, driver, rationale, question, author}
                                             → consultant correction (rule A21) tagged as an AI-assisted estimate

The constraint proposal is saved, if the user wants, through POST /api/constraints (always created as `proposed`).
Settings are read at each call (environment, then `.env` at the repo root), so no restart is needed.
Suggestions answer 503 when the assistant is off; the tool works without it.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import pandas as pd
import yaml
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

from backend.chatbot import estimate_assist, label_assist, mapping_assist
from backend.chatbot.assist_common import load_cfg
from backend.chatbot.client import LLMError
from backend.chatbot.config import load_settings
from backend.chatbot.translator import ProposalError, build_context, propose_constraint
from backend.ingestion import normalize as nz

from .store import Paths, Store, clean


class ProposeIn(BaseModel):
    text: str


class FileIn(BaseModel):
    file: str


class AcceptMappingIn(BaseModel):
    file: str
    sources: list[dict]
    author: str
    confirmed: list[str] = []     # keys '<source id>.<field>' of the hypotheses the consultant confirmed


class ItemsIn(BaseModel):
    item_ids: list[str]


class ItemIn(BaseModel):
    item_id: str


class AcceptLabelIn(BaseModel):
    item_id: str
    target: str
    author: str
    reason: str = ""


class AcceptEstimateIn(BaseModel):
    item_id: str
    method: str
    peers: list[str] = []
    driver: str | None = None
    rationale: str = ""
    question: str = ""
    author: str


def _err(e: ProposalError) -> HTTPException:
    return HTTPException(422, str(e) + (f" — {'; '.join(e.errors)}" if e.errors else ""))


def register(app: FastAPI, paths: Paths, store: Store, jobs: Any = None) -> None:
    mapping_path = paths.root / "config" / "mapping.yaml"
    vocab_path = paths.root / "config" / "reference" / "vocabulary.yaml"

    def settings_or_503():
        settings = load_settings(paths.root)
        problem = settings.problem()
        if problem:
            raise HTTPException(503, problem)
        return settings

    def mapping() -> dict:
        return yaml.safe_load(mapping_path.read_text(encoding="utf-8")) or {}

    def cfg_path(m: dict, key: str, default: str) -> Path:
        return paths.resolve(m.get("paths", {}).get(key, default))

    def raw_file(m: dict, name: str) -> Path:
        raw = cfg_path(m, "raw", "data/raw")
        f = raw / name
        if "/" in name or "\\" in name or ".." in name or not f.is_file() or f.suffix.lower() not in (".xlsx", ".csv"):
            raise HTTPException(404, f"'{name}' is not an .xlsx / .csv file of {raw.name}/")
        return f

    def mapped(m: dict, f: Path) -> list[str]:
        p = m.get("paths", {})
        return [s["id"] for s in m.get("sources", [])
                if paths.resolve(s["file"].format(raw=p.get("raw", "data/raw"), template=p.get("template", "")))
                .resolve() == f.resolve()]

    def log_items(ids: list[str]) -> list[dict]:
        qa = store.qa()
        if qa is None:
            raise HTTPException(404, "quality report not found — run the pipeline first")
        by_id = {r["item_id"]: r for r in qa.get("validation_log", [])}
        missing = [i for i in ids if i not in by_id]
        if missing:
            raise HTTPException(404, f"not in the validation log: {', '.join(missing)}")
        return [by_id[i] for i in ids]

    def data_or_404():
        data = store.consolidated()
        if data is None:
            raise HTTPException(404, "consolidated Excel not found — run the pipeline first")
        return data

    def benchmarks():
        try:
            from backend.location.benchmarks import load_benchmarks, load_config
            bcfg = load_config()
            p = paths.resolve(bcfg.get("path", "data/benchmarks/benchmarks.xlsx"))
            return load_benchmarks(p, bcfg) if p.exists() else None
        except Exception:  # noqa: BLE001 — without benchmarks the method is simply not offered
            return None

    def call(fn):
        try:
            return clean(fn())
        except ProposalError as e:
            raise _err(e) from e
        except LLMError as e:
            raise HTTPException(502, f"AI assistant: {e}") from e

    # ------------------------------------------------------------------ 1) mapping
    @app.post("/api/assistant/suggest-mapping")
    def suggest_mapping(body: FileIn):
        settings = settings_or_503()
        m = mapping()
        f = raw_file(m, body.file)
        ids = mapped(m, f)
        if ids:
            raise HTTPException(409, f"{f.name} is already read by the mapping ({', '.join(ids)})")
        return call(lambda: mapping_assist.suggest_mapping(f, m, settings, load_cfg(paths.root).get("mapping", {})))

    @app.post("/api/assistant/accept-mapping", status_code=201)
    def accept_mapping(body: AcceptMappingIn):
        m = mapping()
        f = raw_file(m, body.file)
        ids = mapped(m, f)
        if ids:
            raise HTTPException(409, f"{f.name} is already read by the mapping ({', '.join(ids)})")
        if not body.author.strip():
            raise HTTPException(422, "author is required")
        model = load_settings(paths.root).model
        return call(lambda: mapping_assist.accept_mapping(f, mapping_path, body.sources, body.author,
                                                          load_cfg(paths.root).get("mapping", {}), model,
                                                          body.confirmed))

    # ------------------------------------------------------------------ 2) labels
    def sites_df() -> pd.DataFrame | None:
        data = store.consolidated()
        return data["sites"] if data is not None else None

    @app.post("/api/assistant/suggest-labels")
    def suggest_labels(body: ItemsIn):
        settings = settings_or_503()
        if not body.item_ids:
            raise HTTPException(422, "select at least one item")
        items = log_items(body.item_ids)
        return call(lambda: label_assist.suggest_labels(items, settings, load_cfg(paths.root), sites_df(),
                                                        nz.load_vocabulary(vocab_path), nz.countries()))

    @app.post("/api/assistant/accept-label", status_code=201)
    def accept_label(body: AcceptLabelIn):
        if not body.author.strip():
            raise HTTPException(422, "author is required")
        item = log_items([body.item_id])[0]
        m = mapping()
        return call(lambda: label_assist.accept_label(
            item, body.target, body.author, body.reason, load_cfg(paths.root), sites_df(), nz.countries(),
            cfg_path(m, "site_aliases", "config/site_aliases.csv"), vocab_path))

    # ------------------------------------------------------------------ 3) estimates
    @app.post("/api/assistant/suggest-estimate")
    def suggest_estimate(body: ItemIn):
        settings = settings_or_503()
        item = log_items([body.item_id])[0]
        data = data_or_404()
        return call(lambda: estimate_assist.suggest_estimate(data, item, settings, load_cfg(paths.root),
                                                             benchmarks()))

    @app.post("/api/assistant/accept-estimate", status_code=201)
    def accept_estimate(body: AcceptEstimateIn):
        item = log_items([body.item_id])[0]
        data = data_or_404()
        m = mapping()
        model = load_settings(paths.root).model
        return call(lambda: estimate_assist.accept(
            data, item, body.method, body.peers, body.driver, body.rationale, body.question, body.author,
            cfg_path(m, "manual_corrections", "config/manual_corrections.csv"), load_cfg(paths.root),
            benchmarks(), model))

    # ------------------------------------------------------------------ constraints
    @app.get("/api/assistant/status")
    def assistant_status():
        return load_settings(paths.root).public()

    @app.post("/api/assistant/propose-constraint")
    def assistant_propose(body: ProposeIn):
        settings = load_settings(paths.root)
        problem = settings.problem()
        if problem:
            raise HTTPException(503, problem)
        try:
            data = store.consolidated()
        except Exception:  # noqa: BLE001 — without data the proposal is still possible, unchecked against ids
            data = None
        try:
            return clean(propose_constraint(body.text, build_context(data), settings))
        except ProposalError as e:
            raise HTTPException(422, str(e) + (f" — {'; '.join(e.errors)}" if e.errors else "")) from e
        except LLMError as e:
            raise HTTPException(502, f"AI assistant: {e}") from e
