"""Contrat de données : les tables de l'Excel consolidé.

C'est la référence partagée par tous les modules (ingestion, qualité, modèle, optimisation, API).
Toute modification ici doit être répercutée dans docs/specs/00_cadrage.md et dans les tests.
"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class TableSpec:
    name: str
    key: tuple[str, ...]
    fields: dict[str, str]           # nom → type : str | float | int | bool
    required: tuple[str, ...] = ()   # champs indispensables pour l'optimisation
    description: str = ""
    aggregate: bool = False          # table « transactionnelle » : les lignes de même clé s'additionnent
    value_fields: tuple[str, ...] = field(default=())

    @property
    def columns(self) -> list[str]:
        return list(self.key) + [f for f in self.fields if f not in self.key]


TABLES: dict[str, TableSpec] = {t.name: t for t in [
    TableSpec("sites", ("site_id",), {
        "site_id": "str", "name": "str", "city": "str", "country": "str", "region": "str", "lat": "float",
        "lon": "float", "site_type": "str", "is_active": "bool", "fixed_cost_eur": "float",
        "closure_cost_eur": "float", "labor_cost_index": "float"},
        required=("site_type", "lat", "lon", "country"),
        description="Référentiel de tous les sites : bottling, distilleries, centres de distribution, candidats greenfield"),
    TableSpec("products", ("product_id",), {
        "product_id": "str", "brand": "str", "quality": "str", "category": "str", "liquid_type": "str",
        "distillery_id": "str", "liters_per_bottle": "float", "complexity_coef": "float", "origin_tag": "str"},
        required=("quality", "category", "liquid_type", "distillery_id", "liters_per_bottle"),
        description="Unités d'optimisation Brand × Qualité"),
    TableSpec("markets", ("market_id",), {
        "market_id": "str", "country": "str", "region": "str", "dc_id": "str"},
        required=("dc_id",), description="Marchés pays et leur centre de distribution de rattachement"),
    TableSpec("parameters", ("key",), {"key": "str", "value": "str", "note": "str"},
              description="Paramètres globaux du modèle (WACC, durée d'annualisation…)"),
    TableSpec("capex_catalog", ("capex_type",), {"capex_type": "str", "value_eur": "float", "note": "str"},
              description="Catalogue des coûts d'investissement et one-off"),
    TableSpec("copackers", ("copacker_id",), {
        "copacker_id": "str", "region": "str", "country": "str", "lat": "float", "lon": "float",
        "capacity_bottles": "float", "cost_per_bottle": "float", "allowed_categories": "str"},
        description="Co-packers mobilisables (option)"),
    TableSpec("lines", ("line_id",), {
        "line_id": "str", "site_id": "str", "liquid_type": "str", "capacity_bottles": "float",
        "fixed_cost_eur": "float", "base_conversion_cost_eur_per_bottle": "float", "is_active": "bool"},
        required=("site_id", "liquid_type", "capacity_bottles", "base_conversion_cost_eur_per_bottle"),
        description="Lignes d'embouteillage"),
    TableSpec("dry_goods_cost", ("region", "quality"), {
        "region": "str", "quality": "str", "glass_eur": "float", "carton_eur": "float", "closure_eur": "float",
        "label_eur": "float"},
        required=("glass_eur", "carton_eur", "closure_eur", "label_eur"),
        description="Coût des matières sèches par bouteille, par région de bottling et qualité"),
    TableSpec("transport_rates", ("region", "flow_type"), {
        "region": "str", "flow_type": "str", "cost_per_km_per_unit": "float", "unit": "str"},
        required=("cost_per_km_per_unit",),
        description="Taux de transport au km : vrac en €/L/km, produit fini en €/bouteille/km"),
    TableSpec("transport_lanes", ("origin_id", "dest_id", "flow_type"), {
        "origin_id": "str", "dest_id": "str", "flow_type": "str", "cost_per_unit": "float", "unit": "str"},
        description="Coûts de lane explicites (prioritaires sur le calcul au km)"),
    TableSpec("demand", ("product_id", "market_id"), {
        "product_id": "str", "market_id": "str", "bottles": "float"},
        required=("bottles",), aggregate=True, value_fields=("bottles",),
        description="Demande annuelle en bouteilles par produit et marché"),
    TableSpec("baseline_allocation", ("product_id", "site_id"), {
        "product_id": "str", "site_id": "str", "bottles": "float"},
        required=("bottles",), aggregate=True, value_fields=("bottles",),
        description="Production actuelle par produit et site de bottling (sert à mesurer les transferts)"),
]}

# Ordre de traitement : une table peut dépendre des tables consolidées avant elle
# (ex. la conversion caisses → bouteilles a besoin des contenances de `products`).
TABLE_ORDER = list(TABLES)

SOURCE_TYPES = ("client_raw", "template", "assumption")
