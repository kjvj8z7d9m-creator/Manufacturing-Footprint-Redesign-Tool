"""Editing the constraint register (config/constraints.yaml) from the dashboard.

- The file is edited in place with ruamel.yaml, so its comments and layout are kept.
- Every change is checked with the same model as the solver (backend.model.constraints.Constraint)
  before it is written: an invalid edit is refused, the file is untouched.
- A new constraint created from the dashboard always starts as `proposed`; validating it is a separate,
  explicit change of status. Each change is stamped in `last_change` (who / when / what).
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

from pydantic import ValidationError
from ruamel.yaml import YAML

from backend.model.constraints import CONSTRAINT_TYPES, Constraint

EDITABLE = {"status", "value", "min_share", "max_share", "description", "rationale", "scope"}
STATUSES = ("proposed", "validated", "disabled", "rejected")


class RegisterError(ValueError):
    pass


def _yaml() -> YAML:
    y = YAML()
    y.preserve_quotes = True
    y.width = 4096
    y.indent(mapping=2, sequence=4, offset=2)
    return y


def _load(path: Path):
    return _yaml().load(path.read_text(encoding="utf-8"))


def _dump(doc, path: Path):
    with path.open("w", encoding="utf-8") as f:
        _yaml().dump(doc, f)


def _plain(v: Any) -> Any:
    if isinstance(v, dict):
        return {str(k): _plain(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_plain(x) for x in v]
    return v


def _check(entry: dict) -> None:
    try:
        Constraint(**_plain(dict(entry)))
    except ValidationError as e:
        raise RegisterError("; ".join(x["msg"] for x in e.errors())) from e


def update(path: Path, cid: str, changes: dict, author: str = "dashboard") -> dict:
    bad = set(changes) - EDITABLE
    if bad:
        raise RegisterError(f"fields not editable from the dashboard: {sorted(bad)}")
    if "status" in changes and changes["status"] not in STATUSES:
        raise RegisterError(f"status must be one of {STATUSES}")
    doc = _load(path)
    entry = next((c for c in doc["constraints"] if c.get("id") == cid), None)
    if entry is None:
        raise KeyError(cid)
    trial = {**_plain(dict(entry)), **changes}
    _check(trial)
    what = ", ".join(f"{k}: {_plain(entry.get(k))!r} → {v!r}" for k, v in changes.items() if _plain(entry.get(k)) != v)
    for k, v in changes.items():
        entry[k] = v
    if what:
        entry["last_change"] = f"{author}, {datetime.now():%Y-%m-%d %H:%M} — {what}"
    _dump(doc, path)
    return _plain(dict(entry))


def create(path: Path, entry: dict, author: str = "dashboard") -> dict:
    """Adds a constraint with status `proposed` (whatever was asked) and the next free id."""
    if entry.get("type") not in CONSTRAINT_TYPES:
        raise RegisterError(f"unknown type '{entry.get('type')}'")
    doc = _load(path)
    nums = [int(c["id"][1:]) for c in doc["constraints"] if str(c.get("id", "")).startswith("C")
            and str(c["id"][1:]).isdigit()]
    new = {"id": f"C{(max(nums) + 1 if nums else 1):03d}", "type": entry["type"],
           "description": entry.get("description", "")}
    for k in ("scope", "distill_in", "bottle_in", "min_share", "max_share", "value", "rationale", "category", "entity",
              "mandatory", "comment"):
        if entry.get(k) not in (None, "", {}):
            new[k] = entry[k]
    new["status"] = "proposed"
    new["source"] = f"{author}, {datetime.now():%Y-%m-%d}"
    _check(new)
    doc["constraints"].append(new)
    _dump(doc, path)
    return new


def read(path: Path) -> list[dict]:
    return [_plain(dict(c)) for c in _load(path)["constraints"]]
