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


def data_path(rel: Path | str, root: Path | str | None = None, data: Path | str | None = None) -> Path:
    """A path read from config/: `data/...` → under the data folder, other relative paths → under the repo root,
    absolute paths unchanged. `data` overrides the data folder (e.g. the dashboard's own data folder)."""
    root = Path(root) if root is not None else ROOT
    p = Path(rel)
    if p.is_absolute():
        return p
    if p.parts and p.parts[0] == DATA_PREFIX:
        return (Path(data) if data is not None else data_dir(root)).joinpath(*p.parts[1:])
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
    if (d / "consolidated" / "consolidated.xlsx").exists():
        return "ready"
    raw = d / "raw"
    if raw.exists() and any(not f.name.startswith(".") for f in raw.iterdir()):
        return "client_files"
    return "empty"


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description="Show the data folder used by the tool")
    ap.add_argument("--state", action="store_true", help="print only ready | client_files | empty")
    ap.add_argument("--dir", action="store_true", help="print only the data folder")
    args = ap.parse_args(argv)
    if args.state or args.dir:
        print(state() if args.state else data_dir())
        return
    d, origin = configured_data_dir()
    print(f"{d}  (from {dict(env=ENV_VAR, default='default <repo>/data').get(origin, 'config/project.yaml')})")


if __name__ == "__main__":
    main()
