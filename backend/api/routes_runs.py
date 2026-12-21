"""Scenario library endpoints: every optimisation run, its metadata, downloads and multi-run comparison.

    GET   /api/runs                         all runs (newest first), with headline KPIs and a `stale` flag
    PATCH /api/runs/{run_id}                change label, description, note or archived
    GET   /api/runs/{run_id}/results.xlsx   the run's full results workbook (every row, never truncated)
    GET   /api/runs/compare.xlsx?ids=a,b    side-by-side comparison workbook (backend/reporting/compare.py)

A rerun "from" a run is a job: POST /api/jobs {"kind": "optimise", "scenario": <name>, "parent": <run_id>}.
"""
from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel

from backend.optimization import library
from backend.reporting.compare import comparison_tables, write_comparison

from .store import Paths, Store


class RunPatch(BaseModel):
    label: str | None = None
    description: str | None = None
    note: str | None = None
    archived: bool | None = None


def register(app: FastAPI, paths: Paths, store: Store, jobs: Any) -> None:
    from .app import _run_view  # shared with the Results page cards

    @app.get("/api/runs")
    def runs(include_archived: bool = True):
        return [_run_view(store, paths, m) for m in library.list_runs(paths.scenarios_dir, include_archived)]

    # declared before /api/runs/{run_id}/… so "compare.xlsx" is never read as a run id
    @app.get("/api/runs/compare.xlsx")
    def compare(ids: str = Query(..., description="comma-separated run ids")):
        run_ids = [i.strip() for i in ids.split(",") if i.strip()]
        if not run_ids or len(run_ids) > 12:
            raise HTTPException(422, "give between 1 and 12 run ids")
        try:
            tables = comparison_tables(paths.scenarios_dir, run_ids, store.data_fingerprint())
        except KeyError as e:
            raise HTTPException(404, str(e)) from e
        out = Path(tempfile.mkdtemp()) / "scenario_comparison.xlsx"
        write_comparison(out, tables)
        return FileResponse(out, filename="scenario_comparison.xlsx",
                            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")

    @app.patch("/api/runs/{run_id}")
    def patch_run(run_id: str, body: RunPatch):
        changes = body.model_dump(exclude_none=True)
        if not changes:
            raise HTTPException(422, "nothing to change")
        try:
            meta = library.update_meta(paths.scenarios_dir, run_id, changes)
        except KeyError:
            raise HTTPException(404, f"run {run_id} not found") from None
        except ValueError as e:
            raise HTTPException(422, str(e)) from e
        return _run_view(store, paths, meta)

    @app.get("/api/runs/{run_id}/results.xlsx")
    def run_workbook(run_id: str, variant: str = "best"):
        if not library.valid_id(run_id) or not (variant in ("", "best") or library.valid_id(variant)):
            raise HTTPException(404, "not found")
        d = paths.scenarios_dir / run_id
        f = d / "results.xlsx" if variant in ("", "best") else d / "alternatives" / variant / "results.xlsx"
        if not f.exists() or not f.resolve().is_relative_to(paths.scenarios_dir.resolve()):
            raise HTTPException(404, "results workbook not found")
        return FileResponse(f, filename=f"{run_id}{'' if variant in ('', 'best') else '-' + variant}.xlsx",
                            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


def register_setup(app: FastAPI, paths: Paths) -> None:
    """GET /api/run-setup: what the run form offers — presets, objectives, optimisable layers, settings."""
    from backend.optimization.model import OBJECTIVES
    from backend.optimization.run import RUN_SETTINGS, load_scenarios, network_layers

    @app.get("/api/run-setup")
    def run_setup():
        presets = load_scenarios(paths.scenarios_cfg) if paths.scenarios_cfg.exists() else {}
        return dict(
            presets=[dict(name=k, label=v.get("label", k), description=v.get("description", ""))
                     for k, v in presets.items()],
            objectives=[dict(name=o, label={"net_of_one_offs": "Savings net of annualised one-off costs",
                                            "recurring_only": "Recurring savings only (one-offs reported)"}[o])
                        for o in OBJECTIVES],
            layers=[dict(name=k, **v) for k, v in network_layers(paths.root / "config" / "network.yaml").items()],
            settings=RUN_SETTINGS)
