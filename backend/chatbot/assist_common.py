"""Shared plumbing of the ingestion proposals (rule A22, validated 2026-12-22): settings file, one question with one retry."""
from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import yaml

from . import client
from .config import LLMSettings
from .translator import ProposalError, parse_json

ROOT = Path(__file__).resolve().parents[2]
NOTE = ("AI suggestion — to validate. Nothing was written: accepting it is your explicit decision, recorded with "
        "your name.")


def load_cfg(root: Path | str = ROOT) -> dict:
    p = Path(root) / "config" / "ai_assistant.yaml"
    if not p.exists():
        p = ROOT / "config" / "ai_assistant.yaml"
    return yaml.safe_load(p.read_text(encoding="utf-8")) or {}


def confidence(v) -> float | None:
    try:
        return max(0.0, min(1.0, float(v)))
    except (TypeError, ValueError):
        return None


def text_list(v) -> list[str]:
    if not v:
        return []
    return [str(x) for x in v] if isinstance(v, list) else [str(v)]


def ask(settings: LLMSettings, system: str, user: str, check: Callable[[dict], tuple[Any, list[str]]],
        what: str, max_tokens: int = 1024, partial_ok: bool = False) -> tuple[Any, dict, int]:
    """Asks once; an invalid answer is sent back once with the errors. Returns (checked result, raw object,
    attempts). After the second invalid answer: ProposalError, unless `partial_ok` (the check then returns a
    result in which the invalid parts were rejected)."""
    messages = [{"role": "user", "content": user}]
    raw, errors = "", list[str]()
    for attempt in (1, 2):
        raw = client.complete(settings, system, messages, max_tokens)
        try:
            obj = parse_json(raw)
            result, errors = check(obj)
        except ProposalError as e:
            obj, result, errors = {}, None, e.errors
        if not errors or (attempt == 2 and partial_ok and result is not None):
            return result, obj, attempt
        messages = messages + [{"role": "assistant", "content": raw},
                     {"role": "user", "content": "Your answer is invalid: " + "; ".join(errors[:30])
                      + ". Answer again with the corrected JSON object only."}]
    raise ProposalError(f"the assistant could not produce a valid {what}", errors, raw)
