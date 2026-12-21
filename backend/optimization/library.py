"""Scenario library: every optimisation run is kept in its own folder, never overwritten.

Layout
    data/scenarios/<run_id>/            run_id = <scenario>-<YYYYMMDD-HHMMSS> (e.g. opti-20261222-013000)
        meta.json                       what the library needs: scenario, label, parent, status, versions…
        results.xlsx / results.json     the full results (see results.py)
        constraints_snapshot.yaml       the register actually used
        alternatives/alt_<i>/           near-optimal footprints
        sensitivity.xlsx / .json        sensitivity analysis launched from this run (optional)

A run is linked to the data it used by `data_fingerprint` (SHA-256 of the consolidated tables), and to an approved
baseline when one with the same fingerprint exists (`data/baselines/<id>/meta.json`). When the consolidated data
changes, older runs are flagged `stale` ("potentially obsolete"): they stay readable, they are never deleted.

Folders written before the library existed (`data/scenarios/<scenario>/` without meta.json) are read as legacy runs
whose run_id is the folder name.
"""
from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any

META = "meta.json"
_ID_OK = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,120}$")

# fields a consultant may change after the run (everything else is a record of what happened)
EDITABLE = ("label", "description", "archived", "note")


def valid_id(run_id: str) -> bool:
    """Run ids are folder names: letters, digits, '-', '_', '.' only (no path separators)."""
    return bool(_ID_OK.match(run_id or "")) and ".." not in run_id


def new_run_id(root: Path, scenario: str, now: datetime | None = None) -> str:
    stem = re.sub(r"[^A-Za-z0-9_-]+", "-", scenario).strip("-") or "run"
    base = f"{stem}-{(now or datetime.now()):%Y%m%d-%H%M%S}"
    run_id, i = base, 2
    while (Path(root) / run_id).exists():
        run_id, i = f"{base}-{i}", i + 1
    return run_id


def write_meta(out_dir: Path, meta: dict[str, Any]) -> Path:
    path = Path(out_dir) / META
    path.write_text(json.dumps(meta, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    return path


def read_meta(run_dir: Path) -> dict[str, Any] | None:
    """Meta of a run folder, or None if the folder holds no results. Legacy folders get a meta built from
    their results.json."""
    run_dir = Path(run_dir)
    res = run_dir / "results.json"
    if not res.exists():
        return None
    meta_path = run_dir / META
    if meta_path.exists():
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
    else:
        js = json.loads(res.read_text(encoding="utf-8"))
        meta = dict(run_id=run_dir.name, scenario=js.get("scenario", run_dir.name),
                    label=js.get("scenario_label", run_dir.name), description=js.get("scenario_description", ""),
                    created_at=js.get("run_at", ""), parent_run_id=None, stamp=js.get("stamp"), legacy=True)
    meta.setdefault("run_id", run_dir.name)
    meta.setdefault("archived", False)
    return meta


def list_runs(root: Path, include_archived: bool = True) -> list[dict[str, Any]]:
    """Every run with results, newest first."""
    root = Path(root)
    if not root.exists():
        return []
    runs = []
    for d in root.iterdir():
        if d.is_dir():
            m = read_meta(d)
            if m is not None and (include_archived or not m.get("archived")):
                runs.append(m)
    return sorted(runs, key=lambda m: (str(m.get("created_at", "")), m["run_id"]), reverse=True)


def latest_runs(root: Path) -> dict[str, dict[str, Any]]:
    """The newest non-archived run of each scenario (what the Results page and the PowerPoint pack show)."""
    out: dict[str, dict[str, Any]] = {}
    for m in list_runs(root, include_archived=False):
        out.setdefault(str(m.get("scenario")), m)
    return out


def resolve(root: Path, key: str) -> Path | None:
    """A run folder from a run id, or the newest run of a scenario name. None if nothing matches."""
    root = Path(root)
    if not valid_id(key):
        return None
    d = root / key
    if (d / "results.json").exists():
        return d
    m = latest_runs(root).get(key)
    return root / m["run_id"] if m else None


def update_meta(root: Path, run_id: str, changes: dict[str, Any]) -> dict[str, Any]:
    """Changes the editable fields of a run (label, description, archived, note). Raises KeyError / ValueError."""
    if not valid_id(run_id):
        raise KeyError(run_id)
    d = Path(root) / run_id
    meta = read_meta(d)
    if meta is None:
        raise KeyError(run_id)
    bad = set(changes) - set(EDITABLE)
    if bad:
        raise ValueError(f"cannot change {sorted(bad)} (editable: {', '.join(EDITABLE)})")
    meta.update(changes)
    meta["last_change"] = datetime.now().isoformat(timespec="seconds")
    meta.pop("legacy", None)
    write_meta(d, meta)
    return meta


def approved_baseline(baselines_dir: Path, fingerprint: str) -> dict[str, Any] | None:
    """The newest approved baseline whose data fingerprint matches (data/baselines/<id>/meta.json)."""
    d = Path(baselines_dir)
    if not d.exists() or not fingerprint:
        return None
    hits = []
    for p in d.glob("*/meta.json"):
        try:
            m = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if m.get("data_fingerprint") == fingerprint:
            hits.append(m)
    return max(hits, key=lambda m: str(m.get("approved_at", ""))) if hits else None
