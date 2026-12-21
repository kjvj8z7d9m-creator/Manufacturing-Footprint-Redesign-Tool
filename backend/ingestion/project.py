"""Project settings (config/project.yaml), edited from the dashboard's Project & Data page.

- `excluded_deliveries`: the data deliveries (`delivery` tags of the sources in config/mapping.yaml) left out of
  ingestion. `python -m backend.ingestion.run` reads them by default; its command-line flags override them.

The file is edited in place with ruamel.yaml, so its comments are kept.
"""
from __future__ import annotations

from pathlib import Path

import yaml
from ruamel.yaml import YAML

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_PATH = ROOT / "config" / "project.yaml"


def load(path: Path | str = DEFAULT_PATH) -> dict:
    p = Path(path)
    cfg = (yaml.safe_load(p.read_text(encoding="utf-8")) or {}) if p.exists() else {}
    cfg["excluded_deliveries"] = [str(d) for d in (cfg.get("excluded_deliveries") or [])]
    return cfg


def excluded_deliveries(path: Path | str = DEFAULT_PATH) -> list[str]:
    return load(path)["excluded_deliveries"]


def deliveries(mapping: dict) -> dict[str, list[str]]:
    """delivery tag → ids of the sources carrying it (untagged sources are always read)."""
    out: dict[str, list[str]] = {}
    for s in mapping.get("sources", []):
        if s.get("delivery"):
            out.setdefault(str(s["delivery"]), []).append(s["id"])
    return out


def save_excluded_deliveries(values: list[str], path: Path | str = DEFAULT_PATH) -> list[str]:
    p = Path(path)
    y = YAML()
    y.indent(mapping=2, sequence=4, offset=2)
    doc = y.load(p.read_text(encoding="utf-8")) if p.exists() else None
    if doc is None:
        doc = {}
    doc["excluded_deliveries"] = sorted(set(values))
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("w", encoding="utf-8") as f:
        y.dump(doc, f)
    return doc["excluded_deliveries"]
