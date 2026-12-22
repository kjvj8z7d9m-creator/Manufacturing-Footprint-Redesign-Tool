"""Read access to the files produced by the pipeline (consolidated Excel, QA report, model review, scenarios).

The API never recomputes anything: it reads what the pipeline wrote, with a small cache keyed on the
files' modification time, so a new run is picked up automatically.
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pandas as pd

from backend.model.io import load_consolidated
from backend.optimization import library
from backend.paths import data_dir, data_path, sub


@dataclass(frozen=True)
class Paths:
    """Repo root (code + config/) and data folder (client data, outside Git: see backend/paths.py)."""
    root: Path
    data: Path

    @classmethod
    def of(cls, root: Path | str, data: Path | str | None = None) -> Paths:
        """`data` defaults to the data folder resolved by backend/paths.py for this repo root."""
        return cls(Path(root), Path(data) if data is not None else data_dir(root))

    def resolve(self, rel: Path | str) -> Path:
        """A path read from config/ (`data/...` → under the data folder, `config/...` → under the repo root)."""
        return data_path(rel, self.root, self.data)

    @property
    def reports_dir(self) -> Path:
        return sub(self.data, "reports")

    @property
    def lock(self) -> Path:
        return self.data / ".footprint.lock"

    @property
    def consolidated(self) -> Path:
        return sub(self.data, "consolidated") / "consolidated.xlsx"

    @property
    def qa_report(self) -> Path:
        return self.consolidated.with_name("qa_report.json")

    @property
    def model_review(self) -> Path:
        return sub(self.data, "model") / "model_review.json"

    @property
    def constraints(self) -> Path:
        return self.root / "config" / "constraints.yaml"

    @property
    def scenarios_cfg(self) -> Path:
        return self.root / "config" / "scenarios.yaml"

    @property
    def scenarios_dir(self) -> Path:
        return sub(self.data, "scenarios")

    @property
    def decisions(self) -> Path:
        return self.root / "config" / "validation_decisions.csv"


def clean(v: Any) -> Any:
    """JSON-safe values (NaN / NA → None, numpy → python)."""
    if isinstance(v, dict):
        return {k: clean(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [clean(x) for x in v]
    if v is None or v is pd.NA or v is pd.NaT:
        return None
    if hasattr(v, "item") and not isinstance(v, (str, bytes)):
        try:
            v = v.item()
        except (ValueError, AttributeError):
            pass
    if isinstance(v, float) and (math.isnan(v) or math.isinf(v)):
        return None
    return v


def records(df: pd.DataFrame) -> list[dict]:
    return [clean(r) for r in df.astype(object).where(df.notna(), None).to_dict("records")]


class Store:
    def __init__(self, paths: Paths):
        self.paths = paths
        self._cache: dict[str, tuple[float, Any]] = {}

    def _cached(self, key: str, path: Path, loader):
        if not path.exists():
            return None
        mtime = path.stat().st_mtime
        hit = self._cache.get(key)
        if hit and hit[0] == mtime:
            return hit[1]
        val = loader(path)
        self._cache[key] = (mtime, val)
        return val

    def json(self, path: Path) -> dict | None:
        return self._cached(f"json:{path}", path, lambda p: json.loads(p.read_text(encoding="utf-8")))

    def consolidated(self):
        return self._cached("consolidated", self.paths.consolidated, load_consolidated)

    def qa(self) -> dict | None:
        return self.json(self.paths.qa_report)

    def review(self) -> dict | None:
        return self.json(self.paths.model_review)

    # ------------------------------------------------------------------ scenarios (library of runs)
    def run_dir(self, key: str) -> Path | None:
        """A run folder from a run id, or the newest run of a scenario name (backend/optimization/library.py)."""
        return library.resolve(self.paths.scenarios_dir, key)

    def scenario_result(self, name: str, variant: str = "best") -> dict | None:
        base = self.run_dir(name)
        if base is None:
            return None
        path = base / "results.json" if variant in ("", "best") else base / "alternatives" / variant / "results.json"
        if not path.resolve().is_relative_to(self.paths.scenarios_dir.resolve()):
            return None
        return self.json(path)

    def data_fingerprint(self) -> str | None:
        """Fingerprint of the current consolidated data (same function as the optimisation), cached on mtime."""
        from backend.optimization.run import data_fingerprint
        return self._cached("data_fingerprint", self.paths.consolidated, lambda p: data_fingerprint(load_consolidated(p)))
