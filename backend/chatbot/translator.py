"""Plain words → a structured constraint PROPOSAL (P6, optional).

`propose_constraint(text, context, settings)` asks the configured LLM to translate a business rule into one of the
supported constraint types (backend/model/constraints.py), then checks the answer server-side with the same model
as the register (`Constraint`) and against the ids / values of the consolidated data. An invalid answer is sent
back once with the errors; a second failure is returned as an error.

It NEVER writes to the register: the user saves the proposal through POST /api/constraints, which always creates
it with status `proposed`. Validating it remains a separate, explicit human decision.

Data sent to the provider: the rule text and the lists of ids / names / tags below (no cost, no volume).
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

import pandas as pd
from pydantic import ValidationError

from backend.model.constraints import (
    CONSTRAINT_TYPES,
    PRODUCT_KEYS,
    SITE_KEYS,
    Constraint,
    Register,
    compile_constraints,
)

from . import client
from .config import LLMSettings

MAX_TEXT = 2000
FIELDS = ("type", "description", "scope", "distill_in", "bottle_in", "value", "min_share", "max_share")

# What each type means, for the prompt (fields and allowed scope keys are read from CONSTRAINT_TYPES)
MEANING = {
    "liquid_segregation": "aged and clear products never share a bottling line (no scope)",
    "origin_rule": "products in scope must be distilled in `distill_in` and/or bottled in `bottle_in` "
                   "(each a site filter, e.g. {\"country\": \"MX\"} or {\"zone\": \"Scotland\"})",
    "forbid_product_site": "products in scope may NOT be bottled at the sites in scope (scope mixes product and "
                           "site keys)",
    "site_lock_open": "bottling sites in scope cannot be closed",
    "site_force_close": "bottling sites in scope must be closed",
    "min_production": "at least `min_share` (0-1) of the demand of each product in scope is bottled at the sites in "
                      "scope (scope mixes product and site keys)",
    "max_production": "at most `max_share` (0-1) of the demand of each product in scope is bottled at the sites in "
                      "scope",
    "min_site_volume": "each bottling site in scope keeps at least `min_share` (0-1) of its current volume",
    "max_line_utilisation": "lines are filled to at most `value` (a share in (0, 1]) of their capacity (no scope)",
    "max_capex": "total capex ceiling, `value` in euros (no scope)",
    "max_closures": "at most `value` (whole number) site closures (no scope)",
    "enable_greenfield": "option: allow new (greenfield) lines, `value` true/false",
    "enable_copacking": "option: allow co-packers, `value` true/false",
    "enable_line_conversion": "option: allow converting a line from clear to aged or back, `value` true/false",
    "custom": "a rule the model cannot express: kept in the register as NOT SUPPORTED, never applied",
}


class ProposalError(ValueError):
    def __init__(self, message: str, errors: list[str] | None = None, raw: str = ""):
        super().__init__(message)
        self.errors = errors or []
        self.raw = raw


@dataclass
class DataContext:
    """Valid ids and values from the consolidated data (empty when the pipeline has not run yet)."""
    bottling: list[dict] = field(default_factory=list)
    distilleries: list[dict] = field(default_factory=list)
    products: list[dict] = field(default_factory=list)
    known: dict[str, set[str]] = field(default_factory=dict)   # scope key → valid values
    data: Any = None                                           # Consolidated, for the preview

    @property
    def available(self) -> bool:
        return bool(self.known)


def _vals(df: pd.DataFrame, col: str) -> set[str]:
    return {str(v) for v in df[col].dropna().unique() if str(v).strip()} if col in df else set()


def build_context(data) -> DataContext:
    if data is None:
        return DataContext()
    sites, products = data["sites"], data["products"]
    cols = ["site_id", "name", "country", "region", "zone"]
    view = sites[[c for c in cols if c in sites]].astype(object).where(sites.notna(), None)
    known: dict[str, set[str]] = {k: _vals(sites, k) for k in SITE_KEYS}
    for k in PRODUCT_KEYS:
        if k == "origin_tag":
            known[k] = {t for s in products[k].dropna() for t in str(s).split(";") if t}
        else:
            known[k] = _vals(products, k)
    pcols = ["product_id", "brand", "quality", "category"]
    return DataContext(
        bottling=view[sites.site_type == "bottling"].to_dict("records"),
        distilleries=view[sites.site_type == "distillery"].to_dict("records"),
        products=products[pcols].astype(str).to_dict("records"),
        known=known, data=data)


# --------------------------------------------------------------------------- #
# Prompt
# --------------------------------------------------------------------------- #
def _type_lines() -> str:
    out = []
    for t, spec in CONSTRAINT_TYPES.items():
        scope = ", ".join(sorted(spec["scope"])) or "none"
        needs = [f for f in spec["needs"] if f != "description"]
        if "one_of" in spec:
            needs.append(" and/or ".join(spec["one_of"]))
        out.append(f"- {t}: {MEANING.get(t, '')}. Required: {', '.join(needs) or '—'}. Scope keys: {scope}.")
    return "\n".join(out)


def _site_line(s: dict) -> str:
    return " | ".join(str(s.get(k) or "-") for k in ("site_id", "name", "country", "region", "zone"))


def build_system_prompt(ctx: DataContext) -> str:
    parts = [
        "You translate a business rule about a spirits bottling network, written in plain words, into ONE structured "
        "constraint for an optimisation model. You only PROPOSE: a human validates it later.",
        "",
        "Supported constraint types:",
        _type_lines(),
        "",
        "Scope = filters; product keys: " + ", ".join(sorted(PRODUCT_KEYS)) + "; site keys: "
        + ", ".join(sorted(SITE_KEYS)) + ". A list means 'any of'. Use ONLY values listed below, spelled exactly. "
        "Countries are ISO-2 codes. Prefer the broadest key that matches the user's words (\"the French sites\" → "
        "{\"country\": \"FR\"}; \"Scotland\" → {\"zone\": \"Scotland\"}; a brand → {\"brand\": ...}). "
        "Shares are fractions between 0 and 1 (50 % → 0.5).",
    ]
    if ctx.available:
        k = ctx.known
        parts += [
            "",
            "Valid values in the current data:",
            "Bottling sites (site_id | name | country | region | zone):",
            *[_site_line(s) for s in ctx.bottling],
            "Distilleries (site_id | name | country | region | zone):",
            *[_site_line(s) for s in ctx.distilleries],
            "Regions: " + ", ".join(sorted(k.get("region", ()))),
            "Zones: " + ", ".join(sorted(k.get("zone", ()))),
            "Categories: " + ", ".join(sorted(k.get("category", ()))),
            "Qualities: " + ", ".join(sorted(k.get("quality", ()))),
            "Liquid types: " + ", ".join(sorted(k.get("liquid_type", ()))),
            "Origin tags: " + ", ".join(sorted(k.get("origin_tag", ()))),
            "Products (product_id brand quality category):",
            *[f"{p['product_id']} {p['brand']} {p['quality']} {p['category']}" for p in ctx.products],
        ]
    parts += [
        "",
        "Answer with ONE JSON object only, no prose, no code fence:",
        '{"type": "...", "description": "short rule in English", "scope": {...}, "distill_in": {...} or null, '
        '"bottle_in": {...} or null, "value": ... or null, "min_share": number or null, "max_share": number or null, '
        '"confidence": 0-1, "interpretation": "one sentence restating the rule as you understood it", '
        '"questions": ["question to the user when the rule is ambiguous"], "supported": true|false, '
        '"reason": "when supported is false: why no supported type fits"}',
        "If no supported type expresses the rule, set supported=false, type=\"custom\", explain in reason, and keep "
        "the user's rule in description. Never invent ids or values. When unsure, lower confidence and ask.",
    ]
    return "\n".join(parts)


# --------------------------------------------------------------------------- #
# Parsing and validation
# --------------------------------------------------------------------------- #
def parse_json(text: str) -> dict:
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", (text or "").strip())
    start, end = t.find("{"), t.rfind("}")
    if start < 0 or end <= start:
        raise ProposalError("the answer is not a JSON object", ["no JSON object found"], text)
    try:
        obj = json.loads(t[start:end + 1])
    except json.JSONDecodeError as e:
        raise ProposalError("the answer is not valid JSON", [f"invalid JSON: {e.msg}"], text) from e
    if not isinstance(obj, dict):
        raise ProposalError("the answer is not a JSON object", ["not an object"], text)
    return obj


def _check_values(filters: dict, what: str, ctx: DataContext, errors: list[str]) -> dict:
    """Values must exist in the data; case-insensitive matches are put back in the data's spelling."""
    out: dict[str, Any] = {}
    for key, v in filters.items():
        valid = ctx.known.get(key, set())
        lower = {x.lower(): x for x in valid}
        items = v if isinstance(v, list) else [v]
        fixed = []
        for x in items:
            sx = str(x)
            if sx in valid:
                fixed.append(sx)
            elif sx.lower() in lower:
                fixed.append(lower[sx.lower()])
            else:
                sample = ", ".join(sorted(valid)[:12]) + (" …" if len(valid) > 12 else "")
                errors.append(f"{what}.{key}: unknown value '{sx}' (valid: {sample})")
        out[key] = fixed if isinstance(v, list) else (fixed[0] if fixed else sx)
    return out


def validate_proposal(obj: dict, ctx: DataContext, text: str) -> tuple[dict, list[str]]:
    """(constraint entry ready for POST /api/constraints, errors). The entry never carries an id or a status."""
    errors: list[str] = []
    supported = obj.get("supported", True) is not False and obj.get("type") != "custom"
    entry: dict[str, Any] = {k: obj.get(k) for k in FIELDS if obj.get(k) not in (None, "", {}, [])}
    if not supported:
        entry = dict(type="custom", description=str(obj.get("description") or text)[:300])
    entry["description"] = str(entry.get("description") or obj.get("interpretation") or text)[:300]
    for k in ("scope", "distill_in", "bottle_in"):
        if k in entry and not isinstance(entry[k], dict):
            errors.append(f"{k} must be an object of filters")
            entry.pop(k)
    if ctx.available:
        for k in ("scope", "distill_in", "bottle_in"):
            if k in entry:
                entry[k] = _check_values(entry[k], k, ctx, errors)
    try:
        Constraint(id="PREVIEW", status="proposed", **entry)
    except (ValidationError, TypeError) as e:
        msgs = [x["msg"] for x in e.errors()] if isinstance(e, ValidationError) else [str(e)]
        errors += msgs
    return entry, errors


def _confidence(v) -> float | None:
    try:
        return max(0.0, min(1.0, float(v)))
    except (TypeError, ValueError):
        return None


def preview(entry: dict, ctx: DataContext) -> dict | None:
    """Effect of the proposal on the current data (same compiler as the model review), nothing is saved."""
    if ctx.data is None:
        return None
    try:
        c = Constraint(id="PREVIEW", status="proposed", **entry)
        comp = compile_constraints(ctx.data, Register([c], []))
    except Exception as e:  # noqa: BLE001 — a preview must never break the proposal
        return dict(error=f"preview not available: {e}")
    row = comp.impact.iloc[0].to_dict() if len(comp.impact) else {}
    checks = comp.findings[comp.findings.constraint_id == "PREVIEW"]
    return dict(products_in_scope=row.get("products_in_scope"), sites_in_scope=row.get("sites_in_scope"),
                pairs_forbidden=row.get("pairs_forbidden"), note=row.get("note") or "",
                checks=checks[["severity", "key", "message"]].to_dict("records"))


def propose_constraint(text: str, ctx: DataContext, settings: LLMSettings) -> dict:
    text = (text or "").strip()
    if not text:
        raise ProposalError("describe the rule in a few words")
    if len(text) > MAX_TEXT:
        raise ProposalError(f"the description is too long (max {MAX_TEXT} characters)")
    system = build_system_prompt(ctx)
    messages = [{"role": "user", "content": f"Business rule: {text}"}]
    raw = ""
    errors: list[str] = []
    for attempt in (1, 2):
        raw = client.complete(settings, system, messages)
        try:
            obj = parse_json(raw)
            entry, errors = validate_proposal(obj, ctx, text)
        except ProposalError as e:
            obj, entry, errors = {}, {}, e.errors
        if not errors:
            questions = obj.get("questions") or []
            return dict(
                proposal=entry, supported=entry["type"] != "custom",
                reason=str(obj.get("reason") or "") if entry["type"] == "custom" else "",
                confidence=_confidence(obj.get("confidence")),
                interpretation=str(obj.get("interpretation") or ""),
                questions=[str(q) for q in questions] if isinstance(questions, list) else [str(questions)],
                preview=preview(entry, ctx), attempts=attempt, model=settings.model,
                data_checked=ctx.available,
                note="Proposal only: nothing was saved. 'Add as proposed' creates it with status proposed; "
                     "it is applied only once validated.")
        messages += [{"role": "assistant", "content": raw},
                     {"role": "user", "content": "Your answer is invalid: " + "; ".join(errors)
                      + ". Answer again with the corrected JSON object only."}]
    raise ProposalError("the assistant could not produce a valid constraint", errors, raw)
