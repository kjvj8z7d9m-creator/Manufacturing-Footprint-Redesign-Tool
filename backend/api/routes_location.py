"""Dashboard API — Center of Gravity page (steps 10–11): benchmark status, template, CoG runs.

Registered by backend/api/app.py (`routes_location.register(app, paths, store, jobs)`). Like the rest of the
API it only READS what the commands wrote (benchmark workbook, <data>/center_of_gravity/<run_id>/results.json)
and LAUNCHES the same command as the terminal (`python -m backend.location.run`) as a background job.
"""
from __future__ import annotations

import tempfile
from pathlib import Path

import yaml
from fastapi import FastAPI, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel

from backend.location import benchmarks as bm
from backend.paths import display

from .jobs import JobManager
from .store import Paths, Store, clean, records

XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


class CogRunIn(BaseModel):
    n_sites: int | None = None          # None = chosen by the solver
    transport_only: bool = False
    archetype: str = "bottling"


def _yaml(path: Path) -> dict:
    return (yaml.safe_load(path.read_text(encoding="utf-8")) or {}) if path.exists() else {}


def register(app: FastAPI, paths: Paths, store: Store, jobs: JobManager) -> None:
    root = paths.root
    bench_cfg_path = root / "config" / "benchmarks.yaml"
    cog_cfg_path = root / "config" / "center_of_gravity.yaml"

    def bench_cfg() -> dict:
        return _yaml(bench_cfg_path)

    def bench_path() -> Path:
        return paths.resolve(bench_cfg().get("path", "data/benchmarks/benchmarks.xlsx"))

    def runs_dir() -> Path:
        return paths.resolve(_yaml(cog_cfg_path).get("output_dir", "data/center_of_gravity"))

    def load_bench():
        p = bench_path()
        return store._cached("benchmarks", p, lambda x: bm.load_benchmarks(
            x, bench_cfg(), countries_path=root / "config" / "reference" / "countries.csv"))

    @app.get("/api/location/benchmarks")
    def benchmark_status():
        p = bench_path()
        if not p.exists():
            return dict(exists=False, path=display(p, root, paths.data), status="missing",
                        hint="Fill the template (download below) and save it at this path, or generate the "
                             "fictional demo benchmarks: python -m demo_data_generator.benchmarks")
        b = load_bench()
        s = bm.summary(b)
        return clean(dict(exists=True, path=display(p, root, paths.data), status=s["status"], fingerprint=s["fingerprint"],
                          tables=s["tables"], findings_by_severity=s["findings_by_severity"],
                          findings=records(b.findings_df),
                          locations=records(b["locations"][["location_id", "country", "region", "city", "lat", "lon",
                                                            "confidence"]]),
                          archetypes=sorted(b["site_archetypes"].archetype.dropna().astype(str).unique())))

    @app.get("/api/location/benchmarks/template")
    def benchmark_template():
        with tempfile.TemporaryDirectory() as tmp:
            f = bm.write_workbook(Path(tmp) / "benchmarks_template.xlsx")
            content = f.read_bytes()
        return Response(content, media_type=XLSX_MIME,
                        headers={"Content-Disposition": 'attachment; filename="benchmarks_template.xlsx"'})

    @app.get("/api/location/settings")
    def cog_settings():
        return clean(_yaml(cog_cfg_path))

    @app.post("/api/location/runs", status_code=202)
    def start_cog(body: CogRunIn):
        if body.archetype not in bm.ARCHETYPES:
            raise HTTPException(422, f"archetype must be one of {bm.ARCHETYPES}")
        if body.n_sites is not None and body.n_sites < 1:
            raise HTTPException(422, "n_sites must be ≥ 1")
        if body.transport_only and body.n_sites is None:
            raise HTTPException(422, "transport-only needs an imposed number of sites")
        spec = f"archetype={body.archetype}" + (f";n_sites={body.n_sites}" if body.n_sites is not None else "") \
            + (";transport_only=1" if body.transport_only else "")
        try:
            return jobs.start("center_of_gravity", spec).view()
        except ValueError as e:
            raise HTTPException(422, str(e)) from e
        except RuntimeError as e:
            raise HTTPException(409, str(e)) from e

    @app.get("/api/location/runs")
    def list_runs():
        d = runs_dir()
        dirs = sorted((p for p in d.iterdir() if (p / "results.json").exists()), key=lambda p: p.name,
                      reverse=True) if d.exists() else []
        out = []
        for p in dirs:
            js = store.json(p / "results.json") or {}
            s = {r.get("item"): r.get("value") for r in js.get("summary", [])}
            out.append(clean(dict(run_id=p.name, run_at=s.get("Run at"), mode=s.get("Mode"),
                                  archetype=s.get("Archetype"), n_sites_mode=s.get("Number of sites"),
                                  sites_opened=s.get("Sites opened"), total_cost=s.get("Total annual cost (EUR)"),
                                  cost_per_bottle=s.get("Cost per bottle (EUR)"), solver_status=s.get("Solver status"))))
        return out

    @app.get("/api/location/runs/{run_id}")
    def get_run(run_id: str):
        d = runs_dir()
        f = d / run_id / "results.json"
        if not f.resolve().is_relative_to(d.resolve()) or not f.exists():
            raise HTTPException(404, f"Center of Gravity run {run_id} not found")
        return clean(store.json(f))
