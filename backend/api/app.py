"""Dashboard API (P5): FastAPI over the files produced by the pipeline.

Pages served: Overview, Data, Quality, Assumptions, Constraints, Results (map). The API reads what the
pipeline wrote; it writes only (a) validation decisions (config/validation_decisions.csv), (b) the constraint
register (config/constraints.yaml) and (c) launches pipeline / optimisation jobs. It works without any LLM.

Run:  python -m backend.api.run   → http://127.0.0.1:8000 (API under /api, built dashboard at /)
"""
from __future__ import annotations

import threading
from datetime import datetime
from pathlib import Path
from typing import Any

import pandas as pd
import yaml
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from backend.model.constraints import CONSTRAINT_TYPES, PRODUCT_KEYS, SITE_KEYS
from backend.model.schemas import TABLES
from backend.optimization import library
from backend.paths import configured_data_dir, ensure_layout
from backend.quality import decisions as dec

from . import (
    freshness,
    locks,
    notifications,
    register,
    routes_assistant,
    routes_constraints,
    routes_export,
    routes_greenfield_focus,
    routes_import_assist,
    routes_location,
    routes_project,
    routes_runs,
)
from .jobs import JobManager
from .store import Paths, Store, clean, records

ROOT = Path(__file__).resolve().parents[2]
NO_DASHBOARD = """<!doctype html><meta charset="utf-8"><title>Dashboard not built</title>
<body style="font-family:system-ui;max-width:720px;margin:40px auto;line-height:1.5">
<h1>The API is running, but the dashboard is not built</h1>
<p>Folder not found: <code>{dist}</code></p>
<p>Get the latest version (VS Code: Source Control → Sync) — the built dashboard is in the repo — or build it
(Node.js 20+):</p>
<pre>cd frontend
npm install
npm run build
cd ..
python -m backend.api.run</pre>
<p>The API itself works: <a href="/docs">/docs</a>, <a href="/api/overview">/api/overview</a>.</p></body>"""
DECISION_STATUSES = ("to_validate", "validated", "rejected", "for_information")


class DecisionIn(BaseModel):
    status: str
    decision: str = ""
    validated_by: str = ""


class ConstraintChange(BaseModel):
    status: str | None = None
    value: Any = None
    min_share: float | None = None
    max_share: float | None = None
    description: str | None = None
    rationale: str | None = None
    author: str = "dashboard"


class ConstraintNew(BaseModel):
    type: str
    description: str = ""
    scope: dict[str, Any] | None = None
    distill_in: dict[str, Any] | None = None
    bottle_in: dict[str, Any] | None = None
    min_share: float | None = None
    max_share: float | None = None
    value: Any = None
    rationale: str = ""
    author: str = "dashboard"


class JobIn(BaseModel):
    kind: str                       # pipeline | demo_data | optimise
    scenario: str | None = None     # optimise: a scenario name or "all"
    allow_not_ready: bool = False
    parent: str | None = None       # optimise: run id this rerun is derived from
    settings: dict[str, Any] | None = None   # optimise: launch options (backend.optimization.run.RUN_SETTINGS)


def _quiet(fn) -> None:
    try:
        fn()
    except Exception:  # noqa: BLE001 — a warm-up must never stop the API
        pass


def create_app(root: Path | str = ROOT, data_dir: Path | str | None = None) -> FastAPI:
    """`root`: repo root (code + config/). `data_dir`: client data folder; default resolved by backend/paths.py
    (FOOTPRINT_DATA_DIR, then `data_dir:` in config/project.yaml, then <root>/data)."""
    paths = Paths.of(root, data_dir)
    try:
        ensure_layout(paths.data)        # numbered folders + README; moves a former flat layout
    except OSError:
        pass
    data_source = "argument" if data_dir is not None else configured_data_dir(paths.root)[1]
    store = Store(paths)
    jobs = JobManager(paths.root, paths.data)
    # warm the data-fingerprint cache (first call hashes the consolidated data: ~2 s) so pages load fast
    threading.Thread(target=lambda: _quiet(store.data_fingerprint), daemon=True).start()
    refresher = freshness.AutoRefresher(paths, jobs)
    if freshness.auto_refresh_enabled(paths.root):
        refresher.start()

    app = FastAPI(title="Manufacturing footprint redesign tool", version="0.5")
    app.add_middleware(CORSMiddleware, allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
                       allow_methods=["*"], allow_headers=["*"])

    def need(v, what: str):
        if v is None:
            raise HTTPException(404, f"{what} not found — run the pipeline first")
        return v

    # ------------------------------------------------------------------ overview
    @app.get("/api/health")
    def health():
        return {"ok": True, "time": datetime.now().isoformat(timespec="seconds")}

    def _running_view() -> dict | None:
        job = jobs.running()
        return job.view(20) if job else None

    @app.get("/api/notifications")
    def get_notifications(limit: int = 60):
        return notifications.read(paths.data, min(max(limit, 1), 300))

    @app.get("/api/data/freshness")
    def data_freshness():
        return clean(dict(freshness.state(paths), last_auto=refresher.last_message))

    @app.post("/api/data/refresh")
    def data_refresh():
        try:
            return jobs.start("pipeline").view()
        except RuntimeError as e:
            raise HTTPException(409, str(e)) from e

    @app.get("/api/overview")
    def overview():
        qa, rv = store.qa(), store.review()
        log = pd.DataFrame((qa or {}).get("validation_log", []))
        log = _with_decisions(log, paths) if len(log) else log
        return clean(dict(
            quality_status=(qa or {}).get("status"), quality_generated_at=(qa or {}).get("generated_at"),
            freshness=freshness.state(paths),
            ready=(rv or {}).get("ready"), readiness=(rv or {}).get("readiness", []),
            baseline_totals=(rv or {}).get("baseline_totals", []),
            to_validate=int((log.status == "to_validate").sum()) if len(log) else 0,
            blocking=int((log.severity == "blocking").sum()) if len(log) else 0,
            scenarios=_scenario_list(store, paths), running_job=_running_view(),
            data_dir=str(paths.data), data_dir_source=data_source, data_lock=locks.read(paths.lock)))

    # ------------------------------------------------------------------ data
    @app.get("/api/data/tables")
    def data_tables():
        data = need(store.consolidated(), "consolidated Excel")
        by_table = {r["table"]: r for r in (store.qa() or {}).get("by_table", [])}
        return [clean(dict(name=n, description=s.description, key=list(s.key), rows=len(data[n]),
                           incomplete=int((data[n]["comment"] != "").sum()), **{k: v for k, v in by_table.get(n, {}).items()
                                                                                if k.startswith(("score", "pct_"))}))
                for n, s in TABLES.items()]

    @app.get("/api/data/tables/{name}")
    def data_table(name: str, offset: int = 0, limit: int = Query(100, le=1000), q: str = ""):
        if name not in TABLES:
            raise HTTPException(404, f"unknown table {name}")
        df = need(store.consolidated(), "consolidated Excel")[name]
        if q:
            mask = df.astype(str).apply(lambda c: c.str.contains(q, case=False, regex=False)).any(axis=1)
            df = df[mask]
        return dict(total=len(df), key=list(TABLES[name].key), columns=list(df.columns),
                    rows=records(df.iloc[offset:offset + limit]))

    @app.get("/api/data/lineage")
    def lineage(table: str, key: str):
        data = need(store.consolidated(), "consolidated Excel")
        lin = data.controls.get("_lineage", pd.DataFrame())
        if lin.empty:
            return []
        return records(lin[(lin.table == table) & (lin.key.astype(str) == key)])

    # ------------------------------------------------------------------ quality
    @app.get("/api/quality")
    def quality():
        qa = need(store.qa(), "quality report")
        return clean({k: qa.get(k) for k in ("status", "generated_at", "by_table", "by_check")})

    @app.get("/api/quality/validation-log")
    def validation_log(category: str = "", status: str = "", severity: str = "", owner: str = ""):
        log = pd.DataFrame(need(store.qa(), "quality report").get("validation_log", []))
        if log.empty:
            return []
        log = _with_decisions(log, paths)
        for col, v in (("category", category), ("status", status), ("severity", severity), ("owner", owner)):
            if v:
                log = log[log[col] == v]
        return records(log)

    @app.put("/api/quality/validation-log/{item_id}")
    def save_decision(item_id: str, body: DecisionIn):
        if body.status not in DECISION_STATUSES:
            raise HTTPException(422, f"status must be one of {DECISION_STATUSES}")
        log = pd.DataFrame(need(store.qa(), "quality report").get("validation_log", []))
        if log.empty or item_id not in set(log.item_id):
            raise HTTPException(404, f"item {item_id} not in the validation log")
        d = dec.load(paths.decisions)
        now = datetime.now()
        row = dict(item_id=item_id, status=body.status, decision=body.decision, validated_by=body.validated_by,
                   validation_date=now.strftime("%Y-%m-%d"),
                   description=str(log.set_index("item_id").at[item_id, "description"]),
                   recorded_at=now.strftime("%Y-%m-%d %H:%M"))
        d = pd.concat([d[d.item_id != item_id], pd.DataFrame([row])], ignore_index=True)
        dec.save(d, paths.decisions)
        return row

    # ------------------------------------------------------------------ assumptions
    @app.get("/api/assumptions")
    def assumptions():
        rv = need(store.review(), "model review")
        return clean(rv.get("assumptions", []))

    # ------------------------------------------------------------------ constraints
    @app.get("/api/constraints")
    def constraints():
        rv = store.review() or {}
        impact = {r["constraint_id"]: r for r in rv.get("constraints", [])}
        checks = rv.get("constraint_checks", [])
        items = []
        for c in register.read(paths.constraints):
            imp = impact.get(c["id"], {})
            items.append(dict(c, supported=c.get("type") != "custom",
                              products_in_scope=imp.get("products_in_scope"), sites_in_scope=imp.get("sites_in_scope"),
                              pairs_forbidden=imp.get("pairs_forbidden"), note=imp.get("note"),
                              checks=[x for x in checks if x.get("constraint_id") == c["id"]]))
        return clean(dict(constraints=items, types=sorted(CONSTRAINT_TYPES), product_keys=sorted(PRODUCT_KEYS),
                          site_keys=sorted(SITE_KEYS), statuses=list(register.STATUSES),
                          note="Changes take effect at the next model review / optimisation run."))

    @app.put("/api/constraints/{cid}")
    def change_constraint(cid: str, body: ConstraintChange):
        changes = body.model_dump(exclude_unset=True)
        author = changes.pop("author", "dashboard")
        try:
            return register.update(paths.constraints, cid, changes, author)
        except KeyError:
            raise HTTPException(404, f"constraint {cid} not found") from None
        except register.RegisterError as e:
            raise HTTPException(422, str(e)) from e

    @app.post("/api/constraints", status_code=201)
    def new_constraint(body: ConstraintNew):
        entry = body.model_dump(exclude_none=True)
        author = entry.pop("author", "dashboard")
        try:
            return register.create(paths.constraints, entry, author)
        except register.RegisterError as e:
            raise HTTPException(422, str(e)) from e

    # ------------------------------------------------------------------ scenarios / results
    @app.get("/api/scenarios")
    def scenarios():
        return _scenario_list(store, paths)

    @app.get("/api/scenarios/{name}")
    def scenario(name: str, variant: str = "best"):
        return clean(need(store.scenario_result(name, variant), f"scenario {name} / {variant}"))

    @app.get("/api/scenarios/{name}/sensitivity")
    def sensitivity(name: str):
        run_dir = store.run_dir(name)
        if run_dir is None:
            raise HTTPException(404, f"no run for {name}")
        path = run_dir / "sensitivity.json"
        return clean(need(store.json(path), f"sensitivity of {name} — run it from the Overview page"))

    # ------------------------------------------------------------------ reports (PowerPoint packs)
    @app.get("/api/reports")
    def reports():
        d = paths.reports_dir
        files = sorted(d.glob("*.pptx"), key=lambda p: p.stat().st_mtime, reverse=True) if d.exists() else []
        return [dict(name=f.name, size_kb=round(f.stat().st_size / 1024), modified=datetime.fromtimestamp(
            f.stat().st_mtime).strftime("%Y-%m-%d %H:%M")) for f in files]

    @app.get("/api/reports/{fname}")
    def report_file(fname: str):
        f = paths.reports_dir / fname
        if f.suffix != ".pptx" or not f.exists() or not f.resolve().is_relative_to(paths.reports_dir.resolve()):
            raise HTTPException(404, "report not found")
        return FileResponse(f, filename=f.name,
                            media_type="application/vnd.openxmlformats-officedocument.presentationml.presentation")

    # ------------------------------------------------------------------ jobs
    @app.post("/api/jobs", status_code=202)
    def start_job(body: JobIn):
        try:
            return jobs.start(body.kind, body.scenario, body.allow_not_ready, parent=body.parent,
                              settings=body.settings).view()
        except ValueError as e:
            raise HTTPException(422, str(e)) from e
        except RuntimeError as e:
            raise HTTPException(409, str(e)) from e

    @app.get("/api/jobs")
    def list_jobs():
        return [j.view(5) for j in jobs.jobs.values()]

    @app.get("/api/jobs/{job_id}")
    def job(job_id: str):
        j = jobs.jobs.get(job_id)
        if j is None:
            raise HTTPException(404, "job not found")
        return j.view()

    # ------------------------------------------------------------------ feature modules
    routes_runs.register(app, paths, store, jobs)
    routes_runs.register_setup(app, paths)
    routes_constraints.register(app, paths, store, jobs)
    routes_assistant.register(app, paths, store)       # optional AI assistant (off without LLM_ENABLED)
    routes_location.register(app, paths, store, jobs)   # Center of Gravity page (benchmarks, CoG runs)
    routes_export.register(app)                          # Excel download of any table / chart
    routes_project.register(app, paths, store, jobs)   # Project & Data, Baseline (backlog steps 6–7)
    routes_greenfield_focus.register(app, paths, store)  # option: Greenfield focus region (non-financial siting)
    routes_import_assist.register(app, paths, store)     # AI-assisted import of benchmark / focus data (A23)

    @app.get("/api/brand/logo", include_in_schema=False)
    def brand_logo(variant: str = "black"):
        """Official logo dropped in config/brand/ (logo-black / logo-white, .svg or .png); 404 if absent."""
        if variant not in ("black", "white"):
            raise HTTPException(404, "unknown variant")
        for ext, mime in (("svg", "image/svg+xml"), ("png", "image/png")):
            f = paths.root / "config" / "brand" / f"logo-{variant}.{ext}"
            if f.exists():
                return FileResponse(f, media_type=mime)
        raise HTTPException(404, "no logo in config/brand/")

    # ------------------------------------------------------------------ built dashboard
    dist = paths.root / "frontend" / "dist"
    if not (dist / "index.html").exists():
        @app.get("/", include_in_schema=False, response_class=HTMLResponse)
        def no_dashboard():
            return HTMLResponse(NO_DASHBOARD.format(dist=dist))
    else:
        app.mount("/assets", StaticFiles(directory=dist / "assets"), name="assets")

        @app.get("/{path:path}", include_in_schema=False)
        def spa(path: str):
            f = dist / path
            return FileResponse(f if path and f.is_file() and f.resolve().is_relative_to(dist.resolve())
                                else dist / "index.html")

    app.state.jobs, app.state.store = jobs, store
    return app


def _with_decisions(log: pd.DataFrame, paths: Paths) -> pd.DataFrame:
    """Decisions saved from the dashboard are shown at once (they are re-applied at every quality run too)."""
    out, _ = dec.apply(log, paths.decisions)
    return out


def _summary_value(summary: list[dict], item: str):
    return next((r["value"] for r in summary if r.get("item") == item), None)


def _scenario_list(store: Store, paths: Paths) -> list[dict]:
    """The newest non-archived run of each scenario (the Results page cards)."""
    order = list(_scenario_defs(paths))
    out = [_run_view(store, paths, meta) for meta in library.latest_runs(paths.scenarios_dir).values()]
    return sorted(out, key=lambda x: (order.index(x["name"]) if x["name"] in order else len(order), x["name"]))


def _scenario_defs(paths: Paths) -> dict:
    if not paths.scenarios_cfg.exists():
        return {}
    return (yaml.safe_load(paths.scenarios_cfg.read_text(encoding="utf-8")) or {}).get("scenarios", {}) or {}


def _run_view(store: Store, paths: Paths, meta: dict) -> dict:
    """One run of the library with its headline KPIs. `name` is the scenario (preset) name, `run_id` the folder."""
    defs = _scenario_defs(paths)
    d = paths.scenarios_dir / meta["run_id"]
    js = store.json(d / "results.json") or {}
    s = js.get("summary", [])
    name = str(meta.get("scenario") or js.get("scenario") or meta["run_id"])
    current = store.data_fingerprint()
    fp = meta.get("data_fingerprint")
    variants = ["best"] + sorted(p.name for p in (d / "alternatives").iterdir()
                                 if (p / "results.json").exists()) if (d / "alternatives").exists() else ["best"]
    return clean(dict(
            name=name, run_id=meta["run_id"], parent_run_id=meta.get("parent_run_id"),
            created_at=meta.get("created_at"), archived=bool(meta.get("archived")), note=meta.get("note", ""),
            baseline_id=meta.get("baseline_id"), baseline_name=meta.get("baseline_name"),
            stale=(None if not fp or current is None else fp != current),
            has_sensitivity=(d / "sensitivity.json").exists(),
            label=meta.get("label") or js.get("scenario_label") or defs.get(name, {}).get("label", name),
            description=meta.get("description") or js.get("scenario_description")
            or defs.get(name, {}).get("description", ""),
            run_at=js.get("run_at"), stamp=js.get("stamp"), variants=variants,
            baseline_cost=_summary_value(s, "Baseline annual cost (EUR)"),
            cost=_summary_value(s, "Optimised annual cost (EUR)"),
            savings=_summary_value(s, "Annual savings (EUR)"), savings_pct=_summary_value(s, "Annual savings (%)"),
            one_off=_summary_value(s, "One-off total (EUR)"), payback_years=_summary_value(s, "Simple payback (years)"),
            recurring_savings=_summary_value(s, "Recurring savings before one-offs (EUR/year)"),
            recurring_savings_pct=_summary_value(s, "Recurring savings (%)"),
            run_seconds=meta.get("run_seconds") or _summary_value(s, "Total run time (s)"),
            sites_open=_summary_value(s, "Bottling sites open (before → after)"),
            sites_closed=_summary_value(s, "Sites closed"),
            lines_active=_summary_value(s, "Lines active (before → after)"),
            solver_status=_summary_value(s, "Solver status"), mip_gap=_summary_value(s, "MIP gap"),
            reproducible=_summary_value(s, "Reproducible")))
