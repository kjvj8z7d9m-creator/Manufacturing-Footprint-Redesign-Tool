"""Where the client data lives: the single source of truth for the data folder.

Client data never goes to Git. By default it is the repo's `data/` folder (ignored by Git); a consultant can
point the tool at any other folder, e.g. a OneDrive / SharePoint folder shared with the team.

Resolution order of the data folder (first match wins):
1. environment variable `FOOTPRINT_DATA_DIR` (absolute path; `~` is expanded; a relative path is read from
   the repo root);
2. `data_dir:` in `config/project.yaml` (same rules);
3. `<repo>/data`.

Paths written in `config/` as `data/...` (mapping.yaml, benchmarks.yaml, optimisation.yaml, ...) are relative to
the data folder: `data/raw` means `<data folder>/raw`. Any other relative path (`config/...`) stays relative to
the repo root; an absolute path is used as is. Use `data_path()` to read such a path, never `ROOT / "data"`.
"""
from __future__ import annotations

import os
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
ENV_VAR = "FOOTPRINT_DATA_DIR"
DATA_PREFIX = "data"

# Physical layout of the data folder, in the order of an engagement. Code and config use the LOGICAL names
# (`data/raw`, `sub(d, "scenarios")`); only this table knows the folder names on disk.
LAYOUT: dict[str, str] = {
    "raw": "01_client_files",
    "templates": "02_templates",
    "consolidated": "03_consolidated",
    "model": "04_model_review",
    "baselines": "05_baselines",
    "scenarios": "06_scenarios",
    "reports": "07_reports",
    "center_of_gravity": "08_center_of_gravity",
    "greenfield_focus": "09_greenfield_focus",
    "benchmarks": "10_benchmarks",
    "imports": "_system/imports",
    "truth": "_system/demo_truth",
    "system": "_system",
}
README_NAME = "README.md"
LAYOUT_VERSION = "2026-12-22"


def _expand(value: str, root: Path) -> Path:
    p = Path(os.path.expandvars(os.path.expanduser(value.strip())))
    return p if p.is_absolute() else (root / p)


def configured_data_dir(root: Path | str | None = None) -> tuple[Path, str]:
    """(data folder, where it comes from: 'env' | 'project.yaml' | 'default')."""
    root = Path(root) if root is not None else ROOT
    env = os.environ.get(ENV_VAR, "").strip()
    if env:
        return _expand(env, root), "env"
    project = root / "config" / "project.yaml"
    if project.exists():
        value = (yaml.safe_load(project.read_text(encoding="utf-8")) or {}).get("data_dir")
        if value not in (None, ""):
            return _expand(str(value), root), "project.yaml"
    return root / DATA_PREFIX, "default"


def data_dir(root: Path | str | None = None) -> Path:
    """The data folder (raw client files, consolidated data, model, scenarios, reports, benchmarks...)."""
    return configured_data_dir(root)[0]


def sub(data: Path | str, name: str) -> Path:
    """Folder `name` (logical: raw, consolidated, scenarios…) inside the data folder `data`."""
    return Path(data) / LAYOUT.get(name, name)


def migrate_layout(data: Path | str | None = None) -> list[str]:
    """Move folders of the former flat layout (raw/, scenarios/…) to the numbered layout; idempotent.
    A folder is moved only when its new place does not exist yet, so nothing is ever overwritten."""
    d = Path(data) if data is not None else data_dir()
    moved = []
    for logical, physical in LAYOUT.items():
        old, new = d / logical, d / physical
        if logical != physical and old.is_dir() and not new.exists():
            new.parent.mkdir(parents=True, exist_ok=True)
            old.rename(new)
            moved.append(f"{logical} → {physical}")
    old_feed, new_feed = d / "notifications.jsonl", d / "_system" / "notifications.jsonl"
    if old_feed.exists() and not new_feed.exists():
        new_feed.parent.mkdir(parents=True, exist_ok=True)
        old_feed.rename(new_feed)
        moved.append("notifications.jsonl → _system/notifications.jsonl")
    return moved


FOLDER_GUIDE = [
    ("01_client_files", "Raw files from the client, as received. Drop them here or on Project & Data → Import. Never edit them."),
    ("02_templates", "Data-collection templates (blank / partial / filled) sent to and received from the client."),
    ("03_consolidated", "Clean data built by the tool: consolidated.xlsx (with the VALIDATION_LOG sheet) and the quality report."),
    ("04_model_review", "Readiness check of the data for the optimisation (model_review.xlsx / .json)."),
    ("05_baselines", "Approved baselines (snapshot of today's network), one folder per approval."),
    ("06_scenarios", "Optimisation runs, one folder per run (<scenario>-<date-time>): results.xlsx, settings, meta."),
    ("07_reports", "PowerPoint packs and scenario comparisons."),
    ("08_center_of_gravity", "Center of Gravity runs, one folder per run."),
    ("09_greenfield_focus", "Greenfield focus studies (candidates, criteria values, scores), one folder per study."),
    ("10_benchmarks", "Benchmark database (benchmarks.xlsx) and its backups."),
    ("_system", "Used by the tool: activity feed, files waiting for an AI-assisted import, demo truth. Do not edit."),
]


def ensure_layout(data: Path | str | None = None) -> Path:
    """Create every folder of the layout and the README that explains them (rewritten when the layout changes)."""
    d = Path(data) if data is not None else data_dir()
    d.mkdir(parents=True, exist_ok=True)
    migrate_layout(d)
    for physical in LAYOUT.values():
        (d / physical).mkdir(parents=True, exist_ok=True)
    readme = d / README_NAME
    marker = f"<!-- layout {LAYOUT_VERSION} -->"
    if not readme.exists() or marker not in readme.read_text(encoding="utf-8", errors="ignore"):
        lines = [marker, "# Footprint redesign tool — data folder", "",
                 "Client data: **never** commit it to Git. Shared with the team (e.g. OneDrive), one run at a time",
                 "(the tool takes a lock, `.footprint.lock`, while it writes).", "", "| Folder | What is inside |",
                 "|---|---|"] + [f"| `{f}` | {t} |" for f, t in FOLDER_GUIDE] + [
                 "", "Written by the tool (backend/paths.py). Folder names are fixed: do not rename them."]
        readme.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return d


def data_path(rel: Path | str, root: Path | str | None = None, data: Path | str | None = None) -> Path:
    """A path read from config/: `data/...` → under the data folder, other relative paths → under the repo root,
    absolute paths unchanged. `data` overrides the data folder (e.g. the dashboard's own data folder)."""
    root = Path(root) if root is not None else ROOT
    p = Path(rel)
    if p.is_absolute():
        return p
    if p.parts and p.parts[0] == DATA_PREFIX:
        base = Path(data) if data is not None else data_dir(root)
        rest = list(p.parts[1:])
        if rest and rest[0] in LAYOUT:
            rest[0] = LAYOUT[rest[0]]
        return base.joinpath(*rest)
    return root / p


def display(p: Path, root: Path | str | None = None, data: Path | str | None = None) -> str:
    """A short label for messages: relative to the data folder (`data/...`) or the repo root when possible."""
    root = Path(root) if root is not None else ROOT
    d = Path(data) if data is not None else data_dir(root)
    for base, prefix in ((d, DATA_PREFIX), (root, "")):
        try:
            rel = p.resolve().relative_to(base.resolve())
        except ValueError:
            continue
        return str(Path(prefix) / rel) if prefix else str(rel)
    return str(p)


def state(root: Path | str | None = None) -> str:
    """What the start scripts do with the data folder: 'ready' (consolidated data found), 'client_files' (raw
    files but no consolidated data yet: run the pipeline, never the demo generator) or 'empty' (demo data)."""
    d = data_dir(root)
    migrate_layout(d) if d.exists() else None
    if (sub(d, "consolidated") / "consolidated.xlsx").exists():
        return "ready"
    raw = sub(d, "raw")
    if raw.exists() and any(not f.name.startswith(".") for f in raw.iterdir()):
        return "client_files"
    return "empty"


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description="Show the data folder used by the tool")
    ap.add_argument("--state", action="store_true", help="print only ready | client_files | empty")
    ap.add_argument("--dir", action="store_true", help="print only the data folder")
    ap.add_argument("--init", action="store_true", help="create the folder layout and its README (moves an old layout)")
    args = ap.parse_args(argv)
    if args.init:
        d = ensure_layout()
        print(f"Data folder ready: {d}")
        return
    if args.state or args.dir:
        print(state() if args.state else data_dir())
        return
    d, origin = configured_data_dir()
    print(f"{d}  (from {dict(env=ENV_VAR, default='default <repo>/data').get(origin, 'config/project.yaml')})")


if __name__ == "__main__":
    main()
