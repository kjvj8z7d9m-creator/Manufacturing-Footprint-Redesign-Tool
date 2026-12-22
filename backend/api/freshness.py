"""Keeps the consolidated data in step with its inputs.

An *input* is a raw client file, the data-collection template, or a config file that ingestion / quality read
(mapping, aliases, vocabulary, assumptions, corrections, validation decisions, deliveries). When an input is newer
than `consolidated/consolidated.xlsx`, the data is out of date:

- the dashboard says so (top bar + Overview) and offers "Update data";
- with `auto_refresh: true` in config/project.yaml (default), the dashboard runs the data pipeline by itself once
  the changed files have been quiet for `SETTLE_S` seconds — the delay lets OneDrive / SharePoint finish syncing
  a file before it is read. A file dropped in the folder by hand and a file uploaded through the Import page are
  treated the same way.

Only the data pipeline (ingestion → quality → model review) is re-run. Optimisation runs are never re-run
automatically: they are flagged "potentially obsolete" in the Scenario library (data fingerprint) and the
consultant decides. Raw files that no mapping entry reads are listed as `unmapped`: they are not ingested until a
mapping is added (by hand or with "Suggest mapping")."""
from __future__ import annotations

import os
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any

import yaml

from . import notifications

SETTLE_S = 60
POLL_S = 20
CONFIG_INPUTS = ("config/mapping.yaml", "config/site_aliases.csv", "config/assumptions.yaml",
                 "config/validation_decisions.csv", "config/project.yaml", "config/reference/vocabulary.yaml")


def _mapping(root: Path) -> dict:
    p = root / "config" / "mapping.yaml"
    return (yaml.safe_load(p.read_text(encoding="utf-8")) or {}) if p.exists() else {}


def _project(root: Path) -> dict:
    p = root / "config" / "project.yaml"
    return (yaml.safe_load(p.read_text(encoding="utf-8")) or {}) if p.exists() else {}


def auto_refresh_enabled(root: Path) -> bool:
    if os.environ.get("FOOTPRINT_AUTO_REFRESH", "").strip() in ("0", "false", "no"):
        return False
    return bool(_project(root).get("auto_refresh", True))


def state(paths: Any, now: float | None = None) -> dict:
    """What changed since the last consolidation, which raw files no mapping reads, and whether it is settled."""
    root, now = Path(paths.root), now or time.time()
    m = _mapping(root)
    p = m.get("paths", {})
    raw = paths.resolve(p.get("raw", "data/raw"))
    tpl = paths.resolve(p.get("template", "data/templates/template.xlsx"))
    cor = paths.resolve(p.get("manual_corrections", "config/manual_corrections.csv"))
    mapped = {paths.resolve(s["file"].format(raw=p.get("raw", "data/raw"), template=p.get("template", ""))).resolve()
              for s in m.get("sources", []) if s.get("file")}
    raw_files = sorted(f for f in raw.iterdir() if f.is_file() and not f.name.startswith((".", "~$"))) \
        if raw.exists() else []
    inputs = [*raw_files, tpl, cor, *(root / c for c in CONFIG_INPUTS)]
    built_p = Path(paths.consolidated)
    built = built_p.stat().st_mtime if built_p.exists() else None
    changed: list[dict[str, Any]] = []
    for f in inputs:
        if f.exists() and (built is None or f.stat().st_mtime > built + 1):
            changed.append(dict(name=f.name, kind="raw" if f.parent == raw else "config",
                                modified=datetime.fromtimestamp(f.stat().st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
                                mtime=f.stat().st_mtime))
    newest: float | None = max((float(c["mtime"]) for c in changed), default=None)
    unmapped = [f.name for f in raw_files if f.resolve() not in mapped and f.name != ".demo_data"]
    return dict(consolidated_at=datetime.fromtimestamp(built).strftime("%Y-%m-%d %H:%M:%S") if built else None,
                up_to_date=not changed and built is not None, changed=changed, unmapped=unmapped,
                settled=newest is None or now - newest >= SETTLE_S,
                settles_in_s=0 if newest is None else max(0, round(SETTLE_S - (now - newest))),
                auto_refresh=auto_refresh_enabled(root))


class AutoRefresher:
    """Background loop: runs the data pipeline when inputs changed and are settled (one attempt per change)."""

    def __init__(self, paths: Any, jobs: Any, poll_s: float = POLL_S):
        self.paths, self.jobs, self.poll_s = paths, jobs, poll_s
        self.last_attempt: tuple | None = None
        self.last_message = ""

    def tick(self, now: float | None = None) -> str | None:
        st = state(self.paths, now)
        if not st["auto_refresh"] or not st["changed"] or not st["settled"] or self.jobs.running():
            return None
        signature = tuple(sorted((c["name"], c["mtime"]) for c in st["changed"]))
        if signature == self.last_attempt:      # this change was already tried (e.g. the pipeline failed)
            return None
        self.last_attempt = signature
        new_raw = [c["name"] for c in st["changed"] if c["kind"] == "raw"]
        if new_raw:
            notifications.log(self.paths.data, "files", f"{len(new_raw)} client file(s) new or changed",
                              ", ".join(new_raw[:6]), "info", "project")
        unmapped = [n for n in st["unmapped"] if n in new_raw]
        if unmapped:
            notifications.log(self.paths.data, "unmapped", f"{len(unmapped)} file(s) not read by any mapping",
                              ", ".join(unmapped[:6]) + " — add a mapping entry", "warning", "project")
        try:
            job = self.jobs.start("pipeline")
        except (RuntimeError, ValueError) as e:  # lock held by a colleague, job already running…
            self.last_message = f"auto refresh postponed: {e}"
            self.last_attempt = None
            return None
        if hasattr(job, "trigger"):
            job.trigger = "automatic"
        self.last_message = f"data pipeline started automatically (job {job.id}) — changed: " + \
            ", ".join(c["name"] for c in st["changed"][:5])
        return job.id

    def start(self):
        def loop():
            while True:
                time.sleep(self.poll_s)
                try:
                    self.tick()
                except Exception:  # noqa: BLE001 — the loop must never stop the API
                    pass
        threading.Thread(target=loop, daemon=True, name="auto-refresh").start()
        return self
