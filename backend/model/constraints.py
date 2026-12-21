"""Constraint register (P3): load, validate and compile business rules into solver-ready restrictions.

- `load_register()` reads `config/constraints.yaml` and validates every entry (type, fields, scope keys).
- `compile_constraints()` turns the rules into concrete restrictions on the current data:
  forbidden (product, line) pairs, sites locked open / forced closed, minimum / maximum production,
  global limits and options. It also checks feasibility before any optimisation is run
  (e.g. a product with no allowed line, a rule of origin broken by the data, not enough capacity).

The effect of every constraint is computed whatever its status (so the dashboard can preview it),
but only constraints with `status: validated` are applied.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

import pandas as pd
import yaml
from pydantic import BaseModel, Field, ValidationError, model_validator

from .io import Consolidated

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_PATH = ROOT / "config" / "constraints.yaml"

PRODUCT_KEYS = {"product_id", "brand", "category", "quality", "liquid_type", "origin_tag"}
SITE_KEYS = {"site_id", "country", "region", "zone"}

# type → which fields it needs and which scope keys it accepts
CONSTRAINT_TYPES: dict[str, dict[str, Any]] = {
    "liquid_segregation": dict(scope=set(), needs=()),
    "origin_rule": dict(scope=PRODUCT_KEYS, needs=("scope",), one_of=("distill_in", "bottle_in")),
    "forbid_product_site": dict(scope=PRODUCT_KEYS | SITE_KEYS, needs=("scope",)),
    "site_lock_open": dict(scope=SITE_KEYS, needs=("scope",)),
    "site_force_close": dict(scope=SITE_KEYS, needs=("scope",)),
    "min_production": dict(scope=PRODUCT_KEYS | SITE_KEYS, needs=("scope", "min_share")),
    "max_production": dict(scope=PRODUCT_KEYS | SITE_KEYS, needs=("scope", "max_share")),
    "min_site_volume": dict(scope=SITE_KEYS, needs=("scope", "min_share")),
    "max_line_utilisation": dict(scope=set(), needs=("value",)),
    "max_capex": dict(scope=set(), needs=()),
    "max_closures": dict(scope=set(), needs=()),
    "enable_greenfield": dict(scope=set(), needs=()),
    "enable_copacking": dict(scope=set(), needs=()),
    "enable_line_conversion": dict(scope=set(), needs=()),
    # a business rule the model cannot express yet (client workshop, Excel template): kept visible in the register
    # as "not supported — backend adaptation required", NEVER applied, never shown as enforced
    "custom": dict(scope=set(), needs=("description",)),
}
OPTION_TYPES = {"enable_greenfield": "greenfield", "enable_copacking": "copacking",
                "enable_line_conversion": "line_conversion"}
Status = Literal["proposed", "validated", "disabled", "rejected"]


class Constraint(BaseModel):
    id: str
    type: str
    description: str = ""
    status: Status = "proposed"
    source: str = ""
    rationale: str = ""
    scope: dict[str, str | list[str]] = Field(default_factory=dict)
    distill_in: dict[str, str | list[str]] | None = None
    bottle_in: dict[str, str | list[str]] | None = None
    min_share: float | None = None
    max_share: float | None = None
    value: Any = None
    # client-facing fields (constraints template); `mandatory` matters for custom rules that are not modelled
    category: str = ""
    entity: str = ""
    mandatory: bool | None = None
    comment: str = ""

    @model_validator(mode="after")
    def _check(self):
        spec = CONSTRAINT_TYPES.get(self.type)
        if spec is None:
            raise ValueError(f"unknown type '{self.type}' (allowed: {', '.join(CONSTRAINT_TYPES)})")
        for f in spec["needs"]:
            if getattr(self, f) in (None, {}, [], ""):
                raise ValueError(f"type '{self.type}' needs '{f}'")
        if "one_of" in spec and not any(getattr(self, f) for f in spec["one_of"]):
            raise ValueError(f"type '{self.type}' needs at least one of {spec['one_of']}")
        bad = set(self.scope) - spec["scope"]
        if bad:
            raise ValueError(f"scope keys not allowed for '{self.type}': {sorted(bad)}")
        for f in ("distill_in", "bottle_in"):
            loc = getattr(self, f)
            if loc and set(loc) - SITE_KEYS:
                raise ValueError(f"{f} keys must be among {sorted(SITE_KEYS)}")
        for f in ("min_share", "max_share"):
            v = getattr(self, f)
            if v is not None and not 0 <= v <= 1:
                raise ValueError(f"{f} must be between 0 and 1")
        if self.type in OPTION_TYPES and self.value is not None and not isinstance(self.value, bool):
            raise ValueError("option value must be true or false")
        if self.type == "max_line_utilisation" and not (isinstance(self.value, (int, float))
                                                         and not isinstance(self.value, bool) and 0 < self.value <= 1):
            raise ValueError("max_line_utilisation value must be a share in (0, 1]")
        if self.type == "max_closures" and self.value is not None and (
                not isinstance(self.value, int) or isinstance(self.value, bool) or self.value < 0):
            raise ValueError("max_closures value must be a whole number ≥ 0")
        return self

    @property
    def is_applied(self) -> bool:
        return self.status == "validated" and self.type != "custom"

    @property
    def is_supported(self) -> bool:
        return self.type != "custom"


@dataclass
class Register:
    constraints: list[Constraint]
    errors: list[dict]          # entries that could not be read: never applied


def load_register(path: Path | str = DEFAULT_PATH) -> Register:
    raw = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    items, errors, seen = [], [], set()
    for i, entry in enumerate(raw.get("constraints") or []):
        try:
            c = Constraint(**entry)
        except ValidationError as e:
            errors.append(dict(id=entry.get("id", f"#{i + 1}"), error="; ".join(x["msg"] for x in e.errors())))
            continue
        if c.id in seen:
            errors.append(dict(id=c.id, error="duplicate id"))
            continue
        seen.add(c.id)
        items.append(c)
    return Register(items, errors)


# --------------------------------------------------------------------------- #
# Matching
# --------------------------------------------------------------------------- #
def _as_list(v) -> list[str]:
    return [str(x) for x in (v if isinstance(v, list) else [v])]


def _match(df: pd.DataFrame, filters: dict, keys: set[str]) -> pd.Series:
    mask = pd.Series(True, index=df.index)
    for k, v in filters.items():
        if k not in keys:
            continue
        wanted = set(_as_list(v))
        col = df[k].astype("string").fillna("")
        if k == "origin_tag":  # tags are ";"-separated
            mask &= col.apply(lambda s, w=wanted: bool(w & {t for t in s.split(";") if t}))
        else:
            mask &= col.isin(wanted)
    return mask


# --------------------------------------------------------------------------- #
# Compilation
# --------------------------------------------------------------------------- #
@dataclass
class Compiled:
    register: Register
    forbidden: pd.DataFrame                     # product_id, line_id, site_id, constraint_id, reason (applied only)
    locked_open: dict[str, list[str]]           # site_id → constraint ids
    forced_closed: dict[str, list[str]]
    production_bounds: pd.DataFrame             # constraint_id, kind (min|max), product_id, site_ids, bottles
    site_bounds: pd.DataFrame                   # constraint_id, site_id, baseline_bottles, bottles (min), applied
    limits: dict[str, Any]
    options: dict[str, bool]
    impact: pd.DataFrame                        # one row per constraint (all statuses)
    findings: pd.DataFrame                      # feasibility / consistency issues
    allowed_lines: pd.DataFrame = field(default=None)  # product_id → number of allowed lines

    @property
    def is_blocking(self) -> bool:
        return bool((self.findings.severity == "blocking").any()) if len(self.findings) else False


def compile_constraints(data: Consolidated, register: Register | None = None) -> Compiled:
    register = register or load_register()
    products = data["products"].copy()
    sites = data["sites"].copy()
    lines = data["lines"][data["lines"].is_active.fillna(True).astype(bool)].copy()
    btl = sites[sites.site_type == "bottling"]
    line_sites = lines.merge(sites[["site_id", "country", "region", "zone"]], on="site_id", how="left")
    demand = data["demand"].groupby("product_id").bottles.sum(min_count=1)
    baseline = data["baseline_allocation"]

    effects: dict[str, pd.DataFrame] = {}
    impact, findings = [], []
    locked: dict[str, list[str]] = {}
    closed: dict[str, list[str]] = {}
    bounds, site_bounds = [], []
    limits: dict[str, Any] = {"max_capex": None, "max_closures": None, "max_line_utilisation": None}
    options = {v: False for v in OPTION_TYPES.values()}
    # usable share of each line's capacity (validated max_line_utilisation), used by the capacity checks below
    util = min([float(c.value) for c in register.constraints
                if c.type == "max_line_utilisation" and c.is_applied] or [1.0])
    line_sites = line_sites.assign(capacity_bottles=line_sites.capacity_bottles * util)
    site_base = baseline.groupby("site_id").bottles.sum()

    def finding(c: Constraint, severity: str, key: str, message: str):
        findings.append(dict(constraint_id=c.id, status=c.status, severity=severity if c.is_applied else "info",
                             key=key, message=message if c.is_applied else f"(if validated) {message}"))

    def pairs(prod_mask: pd.Series, line_mask: pd.Series, c: Constraint, reason: str) -> pd.DataFrame:
        p = products.loc[prod_mask, ["product_id"]]
        l = line_sites.loc[line_mask, ["line_id", "site_id"]]
        out = p.merge(l, how="cross")
        out["constraint_id"], out["reason"] = c.id, reason
        return out

    for c in register.constraints:
        row = dict(constraint_id=c.id, type=c.type, status=c.status, applied=c.is_applied, supported=c.is_supported,
                   description=c.description, products_in_scope=None, sites_in_scope=None, pairs_forbidden=0,
                   note="")
        if c.type == "liquid_segregation":
            known = products.liquid_type.notna()
            parts = [pairs(known & (products.liquid_type == lt), line_sites.liquid_type.notna()
                           & (line_sites.liquid_type != lt), c, f"{lt} product on a non-{lt} line")
                     for lt in ("clear", "aged")]
            effects[c.id] = pd.concat(parts, ignore_index=True)
            row["products_in_scope"] = int(known.sum())
            for pid in products.product_id[~known]:
                finding(c, "blocking", pid, "Liquid type unknown: the product cannot be placed safely")
            for lid in line_sites.line_id[line_sites.liquid_type.isna()]:
                finding(c, "blocking", lid, "Line liquid type unknown: the line cannot be used safely")

        elif c.type in ("origin_rule", "forbid_product_site"):
            pm = _match(products, c.scope, PRODUCT_KEYS)
            row["products_in_scope"] = int(pm.sum())
            if not pm.any():
                finding(c, "warning", "", "Scope matches no product")
            if c.type == "forbid_product_site":
                lm = _match(line_sites, c.scope, SITE_KEYS)
                effects[c.id] = pairs(pm, lm, c, c.description or "forbidden pair")
            else:
                if c.distill_in:  # distilleries are fixed in V1: the rule is a data check
                    dist = sites.set_index("site_id")
                    ok_dist = set(dist.index[_match(dist.reset_index(), c.distill_in, SITE_KEYS).values])
                    for _, p in products[pm].iterrows():
                        if pd.isna(p.distillery_id):
                            finding(c, "blocking", p.product_id, "Distillery unknown: rule of origin cannot be checked")
                        elif p.distillery_id not in ok_dist:
                            finding(c, "blocking", p.product_id,
                                    f"Distilled at {p.distillery_id}, outside {c.distill_in}: the data breaks the rule")
                if c.bottle_in:
                    allowed = _match(line_sites, c.bottle_in, SITE_KEYS)
                    effects[c.id] = pairs(pm, ~allowed, c, f"must be bottled in {c.bottle_in}")
                    row["sites_in_scope"] = int(line_sites.loc[allowed, "site_id"].nunique())
                    # aggregate capacity check (necessary, not sufficient: capacity is shared)
                    for lt in ("clear", "aged"):
                        dem = demand.reindex(products.product_id[pm & (products.liquid_type == lt)]).sum()
                        cap = line_sites.loc[allowed & (line_sites.liquid_type == lt), "capacity_bottles"].sum()
                        if dem > 0 and dem > cap:
                            finding(c, "blocking", lt, f"Demand {dem / 1e6:.1f} M btl > capacity of allowed "
                                                       f"{lt} lines {cap / 1e6:.1f} M btl")
                else:
                    row["note"] = "Bottling allowed anywhere"

        elif c.type in ("site_lock_open", "site_force_close"):
            sm = _match(btl, c.scope, SITE_KEYS)
            ids = list(btl.site_id[sm])
            row["sites_in_scope"] = len(ids)
            if not ids:
                finding(c, "warning", "", "Scope matches no bottling site")
            if c.is_applied:
                target = locked if c.type == "site_lock_open" else closed
                for s in ids:
                    target.setdefault(s, []).append(c.id)

        elif c.type in ("min_production", "max_production"):
            pm = _match(products, {k: v for k, v in c.scope.items() if k in PRODUCT_KEYS}, PRODUCT_KEYS)
            sm = _match(btl, {k: v for k, v in c.scope.items() if k in SITE_KEYS}, SITE_KEYS)
            site_ids = list(btl.site_id[sm])
            row["products_in_scope"], row["sites_in_scope"] = int(pm.sum()), len(site_ids)
            share = c.min_share if c.type == "min_production" else c.max_share
            if not pm.any() or not site_ids:
                finding(c, "warning", "", "Scope matches no product or no bottling site "
                                          "(product absent from the product master?)")
            for pid in products.product_id[pm]:
                vol = demand.get(pid)
                if vol is None or pd.isna(vol):
                    finding(c, "blocking", pid, "No demand for the product: the bound cannot be computed")
                    continue
                bounds.append(dict(constraint_id=c.id, kind=c.type.split("_")[0], product_id=pid,
                                   site_ids=";".join(site_ids), bottles=share * vol, applied=c.is_applied))
                current = baseline[(baseline.product_id == pid) & baseline.site_id.isin(site_ids)].bottles.sum()
                if c.type == "min_production" and current < share * vol:
                    finding(c, "warning", pid, f"Currently {current / 1e6:.2f} M btl on {site_ids}, below the "
                                               f"required {share * vol / 1e6:.2f} M btl: a transfer in is needed")

        elif c.type == "min_site_volume":
            sm = _match(btl, c.scope, SITE_KEYS)
            row["sites_in_scope"] = int(sm.sum())
            row["note"] = f"keep ≥ {c.min_share:.0%} of the current volume of each site"
            if not sm.any():
                finding(c, "warning", "", "Scope matches no bottling site")
            for sid in btl.site_id[sm]:
                cur = float(site_base.get(sid, 0.0))
                assert c.min_share is not None   # required for this type, checked when the register is read
                need = c.min_share * cur
                site_bounds.append(dict(constraint_id=c.id, site_id=sid, baseline_bottles=cur, bottles=need,
                                        applied=c.is_applied))
                cap = line_sites.loc[line_sites.site_id == sid, "capacity_bottles"].sum()
                if need > cap:
                    finding(c, "blocking", sid, f"Minimum {need / 1e6:.1f} M btl > usable capacity {cap / 1e6:.1f} M btl")

        elif c.type == "max_line_utilisation":
            if c.is_applied:
                limits["max_line_utilisation"] = float(c.value)
            row["note"] = f"lines filled to at most {float(c.value):.0%} of their capacity"

        elif c.type in ("max_capex", "max_closures"):
            if c.is_applied:
                limits[c.type] = c.value
            row["note"] = f"value = {c.value}"

        elif c.type in OPTION_TYPES:
            if c.is_applied:
                options[OPTION_TYPES[c.type]] = bool(c.value)
            row["note"] = f"value = {c.value}"

        elif c.type == "custom":
            row["note"] = ("NOT SUPPORTED — backend adaptation required; never applied"
                           + (" (MANDATORY for the client)" if c.mandatory else ""))
            if c.mandatory and c.status != "rejected":
                findings.append(dict(constraint_id=c.id, status=c.status, severity="warning", key=c.entity,
                                     message="Mandatory client rule not modelled: results do not enforce it"))

        row["pairs_forbidden"] = int(len(effects.get(c.id, ())))
        impact.append(row)

    applied_ids = {c.id for c in register.constraints if c.is_applied}
    forb_cols = ["product_id", "line_id", "site_id", "constraint_id", "reason"]
    forbidden = pd.concat([e for k, e in effects.items() if k in applied_ids] or [pd.DataFrame(columns=forb_cols)],
                          ignore_index=True)[forb_cols]
    bounds_df = pd.DataFrame(bounds, columns=["constraint_id", "kind", "product_id", "site_ids", "bottles", "applied"])
    site_bounds_df = pd.DataFrame(site_bounds, columns=["constraint_id", "site_id", "baseline_bottles", "bottles",
                                                        "applied"])
    for sid in sorted(set(site_bounds_df.site_id[site_bounds_df.applied]) & set(closed)):
        findings.append(dict(constraint_id=";".join(closed[sid]), status="validated", severity="blocking", key=sid,
                             message="Site forced closed but must keep a minimum volume"))

    # cross-constraint checks on the applied set
    for s in sorted(set(locked) & set(closed)):
        findings.append(dict(constraint_id=";".join(locked[s] + closed[s]), status="validated", severity="blocking",
                             key=s, message="Site both locked open and forced closed"))
    banned = forbidden.groupby("product_id").line_id.nunique() if len(forbidden) else pd.Series(dtype=int)
    allowed_lines = pd.DataFrame({"product_id": products.product_id})
    allowed_lines["allowed_lines"] = len(lines) - allowed_lines.product_id.map(banned).fillna(0).astype(int)
    for pid in allowed_lines.product_id[allowed_lines.allowed_lines == 0]:
        findings.append(dict(constraint_id="", status="validated", severity="blocking", key=pid,
                             message="No line is allowed for this product under the validated constraints"))
    ok_pairs = None
    for _, b in bounds_df[bounds_df.applied & (bounds_df.kind == "min")].iterrows():
        sids = b.site_ids.split(";") if b.site_ids else []
        if ok_pairs is None:
            ok_pairs = line_sites[["line_id", "site_id", "capacity_bottles"]]
        cand = ok_pairs[ok_pairs.site_id.isin(sids)]
        cand = cand[~cand.line_id.isin(forbidden[forbidden.product_id == b.product_id].line_id)]
        if cand.capacity_bottles.sum() < b.bottles:
            findings.append(dict(constraint_id=b.constraint_id, status="validated", severity="blocking",
                                 key=b.product_id, message=f"Minimum {b.bottles / 1e6:.2f} M btl on {sids} but only "
                                                           f"{cand.capacity_bottles.sum() / 1e6:.2f} M btl of allowed capacity"))
    for e in register.errors:
        findings.append(dict(constraint_id=e["id"], status="invalid", severity="blocking", key="",
                             message=f"Unreadable constraint (not applied): {e['error']}"))

    fcols = ["constraint_id", "status", "severity", "key", "message"]
    return Compiled(register=register, forbidden=forbidden, locked_open=locked, forced_closed=closed,
                    production_bounds=bounds_df, site_bounds=site_bounds_df, limits=limits, options=options,
                    impact=pd.DataFrame(impact), findings=pd.DataFrame(findings, columns=fcols),
                    allowed_lines=allowed_lines)
