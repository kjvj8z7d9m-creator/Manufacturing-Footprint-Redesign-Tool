"""Data contract: the tables of the consolidated Excel.

This is the shared reference for every module (ingestion, quality, model, optimisation, API).
Any change here must be reflected in docs/specs/00_scoping.md and in the tests.
"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class TableSpec:
    name: str
    key: tuple[str, ...]
    fields: dict[str, str]           # name → type: str | float | int | bool
    required: tuple[str, ...] = ()   # fields the optimisation cannot do without
    description: str = ""
    aggregate: bool = False          # "transactional" table: rows with the same key are summed
    value_fields: tuple[str, ...] = field(default=())

    @property
    def columns(self) -> list[str]:
        return list(self.key) + [f for f in self.fields if f not in self.key]


TABLES: dict[str, TableSpec] = {t.name: t for t in [
    TableSpec("sites", ("site_id",), {
        "site_id": "str", "name": "str", "city": "str", "country": "str", "region": "str", "zone": "str", "lat": "float",
        "lon": "float", "site_type": "str", "is_active": "bool", "fixed_cost_eur": "float",
        "closure_cost_eur": "float", "labor_cost_index": "float"},
        required=("site_type", "lat", "lon", "country"),
        description="Master of all sites: bottling plants, distilleries, distribution centres, greenfield candidates"),
    TableSpec("products", ("product_id",), {
        "product_id": "str", "brand": "str", "quality": "str", "category": "str", "liquid_type": "str",
        "distillery_id": "str", "liters_per_bottle": "float", "complexity_coef": "float", "origin_tag": "str"},
        required=("quality", "category", "liquid_type", "distillery_id", "liters_per_bottle", "complexity_coef"),
        description="Optimisation units: Brand × Quality"),
    TableSpec("markets", ("market_id",), {
        "market_id": "str", "country": "str", "region": "str", "dc_id": "str"},
        required=("dc_id",), description="Country markets and the distribution centre serving them"),
    TableSpec("parameters", ("key",), {"key": "str", "value": "str", "note": "str"},
              description="Global model parameters (WACC, annualisation period…)"),
    TableSpec("capex_catalog", ("capex_type",), {"capex_type": "str", "value_eur": "float", "note": "str"},
              description="Catalogue of capex and one-off costs"),
    TableSpec("copackers", ("copacker_id",), {
        "copacker_id": "str", "region": "str", "country": "str", "lat": "float", "lon": "float",
        "capacity_bottles": "float", "cost_per_bottle": "float", "allowed_categories": "str"},
        description="Available co-packers (option)"),
    TableSpec("lines", ("line_id",), {
        "line_id": "str", "site_id": "str", "liquid_type": "str", "capacity_bottles": "float",
        "fixed_cost_eur": "float", "variable_conversion_cost_eur_per_bottle": "float", "is_active": "bool"},
        required=("site_id", "liquid_type", "capacity_bottles", "variable_conversion_cost_eur_per_bottle"),
        description="Bottling lines. Conversion cost = line fixed cost (absorbed by volume) "
                    "+ variable cost per bottle × product complexity"),
    TableSpec("dry_goods_cost", ("region", "quality"), {
        "region": "str", "quality": "str", "glass_eur": "float", "carton_eur": "float", "closure_eur": "float",
        "label_eur": "float"},
        required=("glass_eur", "carton_eur", "closure_eur", "label_eur"),
        description="Dry goods cost per bottle, by bottling region and quality"),
    TableSpec("transport_rates", ("region", "flow_type"), {
        "region": "str", "flow_type": "str", "cost_per_km_per_unit": "float", "unit": "str"},
        required=("cost_per_km_per_unit",),
        description="Per-km transport rates: bulk in EUR/L/km, finished goods in EUR/bottle/km"),
    TableSpec("transport_lanes", ("origin_id", "dest_id", "flow_type"), {
        "origin_id": "str", "dest_id": "str", "flow_type": "str", "cost_per_unit": "float", "unit": "str"},
        description="Explicit lane costs (take precedence over the per-km calculation)"),
    TableSpec("demand", ("product_id", "market_id"), {
        "product_id": "str", "market_id": "str", "bottles": "float"},
        required=("bottles",), aggregate=True, value_fields=("bottles",),
        description="Annual demand in bottles by product and market"),
    TableSpec("baseline_allocation", ("product_id", "site_id"), {
        "product_id": "str", "site_id": "str", "bottles": "float"},
        required=("bottles",), aggregate=True, value_fields=("bottles",),
        description="Current production by product and bottling site (used to measure transfers)"),
]}

# Processing order: a table may depend on tables consolidated before it
# (e.g. converting cases to bottles needs the bottle sizes from `products`).
TABLE_ORDER = list(TABLES)

# consultant_correction: a value corrected by hand from the dashboard (config/manual_corrections.csv) —
# highest priority, applied after the merge, always traced (rule A21 of docs/rules/ingestion_rules.md, proposed).
SOURCE_TYPES = ("consultant_correction", "client_raw", "template", "assumption")
