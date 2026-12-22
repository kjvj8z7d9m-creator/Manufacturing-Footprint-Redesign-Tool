"""Dashboard API — Center of Gravity page (steps 10–11): benchmark status, template, CoG runs.

Registered by backend/api/app.py (`routes_location.register(app, paths, store, jobs)`). Like the rest of the
API it only READS what the commands wrote (benchmark workbook, <data>/center_of_gravity/<run_id>/results.json)
and LAUNCHES the same command as the terminal (`python -m backend.location.run`) as a background job.
"""
from __future__ import annotations

import shutil
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Annotated

import yaml
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel

from backend.location import benchmarks as bm
from backend.paths import display

from . import notifications
from .jobs import JobManager
from .store import Paths, Store, clean, records

XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
MAX_UPLOAD = 20 * 1024 * 1024
FICTIONAL_TAG = "FICTIONAL"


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

    def where(p: Path) -> dict:
        backups = sorted(p.parent.glob(f"{p.stem}_*{p.suffix}")) if p.parent.exists() else []
        return dict(path=display(p, root, paths.data), folder=display(p.parent, root, paths.data), file=p.name,
                    folder_abs=str(p.parent.resolve()), backups=[b.name for b in backups[-5:]][::-1])

    def origin(b) -> str:
        """demo = every row's source says FICTIONAL (demo generator); otherwise provided by the client / team."""
        srcs = [str(x) for t in b.tables.values() for x in t.source.dropna()]
        if srcs and all(FICTIONAL_TAG in x.upper() for x in srcs):
            return "demo"
        return "provided"

    @app.get("/api/location/benchmarks")
    def benchmark_status():
        p = bench_path()
        if not p.exists():
            return dict(exists=False, **where(p), status="missing", origin="missing",
                        hint="Fill the template (download below) and drop it here — or save it at this path — or "
                             "import another format with the AI assistant. Fictional demo benchmarks: "
                             "python -m demo_data_generator.benchmarks")
        b = load_bench()
        s = bm.summary(b)
        return clean(dict(exists=True, **where(p), status=s["status"], fingerprint=s["fingerprint"],
                          origin=origin(b), modified=datetime.fromtimestamp(p.stat().st_mtime).isoformat(timespec="seconds"),
                          tables=s["tables"], findings_by_severity=s["findings_by_severity"],
                          findings=records(b.findings_df),
                          locations=records(b["locations"][["location_id", "country", "region", "city", "lat", "lon",
                                                            "confidence"]]),
                          archetypes=sorted(b["site_archetypes"].archetype.dropna().astype(str).unique())))

    @app.post("/api/location/benchmarks/upload", status_code=201)
    async def benchmark_upload(file: Annotated[UploadFile, File()], confirm: Annotated[bool, Form()] = False):
        """A filled TEMPLATE replaces the workbook after validation (previous one kept as <name>_<timestamp>.xlsx).
        Blocking findings → 409 with the findings, nothing replaced, unless `confirm`."""
        name = Path(file.filename or "").name
        if not name.lower().endswith(".xlsx"):
            raise HTTPException(422, "an .xlsx file in the benchmark template layout is expected")
        content = await file.read(MAX_UPLOAD + 1)
        if len(content) > MAX_UPLOAD:
            raise HTTPException(413, "file larger than 20 MB")
        p = bench_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(f".upload_{p.name}")
        tmp.write_bytes(content)
        try:
            try:
                from openpyxl import load_workbook
                wb = load_workbook(tmp, read_only=True)
                sheets = set(wb.sheetnames)
                wb.close()
            except Exception as e:  # noqa: BLE001 — any unreadable file
                raise HTTPException(422, f"not a readable Excel file ({e.__class__.__name__})") from e
            if not sheets & set(bm.TABLES):
                raise HTTPException(422, "no sheet of the benchmark template found (locations, labour, energy…): "
                                         "use 'Import another format (AI)' for other layouts")
            b = bm.load_benchmarks(tmp, bench_cfg(), countries_path=root / "config" / "reference" / "countries.csv")
            report = dict(status=b.status, findings_by_severity=bm.summary(b)["findings_by_severity"],
                          findings=records(b.findings_df))
            if b.status == "blocking" and not confirm:
                raise HTTPException(409, dict(message=f"{len(b.blocking)} blocking finding(s): the workbook was NOT "
                                                      "replaced. Fix the file, or confirm to replace it anyway.",
                                              **clean(report)))
            backup = None
            if p.exists():
                backup = p.with_name(f"{p.stem}_{datetime.now():%Y%m%d_%H%M%S}{p.suffix}")
                shutil.copy2(p, backup)
            tmp.replace(p)
        finally:
            tmp.unlink(missing_ok=True)
        notifications.log(paths.data, "benchmarks", "Benchmark workbook replaced",
                          f"{name} → {display(p, root, paths.data)} ({report['status']})",
                          "warning" if report["status"] == "blocking" else "success", "cog")
        return clean(dict(replaced=True, path=display(p, root, paths.data),
                          backup=display(backup, root, paths.data) if backup else None, **report))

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
