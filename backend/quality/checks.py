"""Contrôles qualité de l'Excel consolidé (P2).

Chaque contrôle est une fonction `(data, cfg) -> list[Finding]`, enregistrée dans `CHECKS`.
Ajouter un contrôle = écrire une fonction et la décorer avec `@check(...)`.

Familles :
- complétude  : les données nécessaires au modèle sont-elles présentes ?
- référentiel : les identifiants utilisés existent-ils dans les référentiels ?
- cohérence   : les tables racontent-elles la même histoire ?
- valeurs     : les valeurs sont-elles plausibles ?
- sources     : contradictions entre sources et anomalies remontées par l'ingestion
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

import numpy as np
import pandas as pd

from backend.model.io import Consolidated
from backend.model.schemas import TABLES

SEVERITIES = ("bloquant", "alerte", "info")


@dataclass
class Finding:
    check_id: str
    family: str
    severity: str
    table: str
    key: str
    message: str
    field: str = ""
    value: str = ""
    action: str = ""


@dataclass
class _Check:
    id: str
    family: str
    title: str
    fn: Callable


CHECKS: list[_Check] = []


def check(id: str, family: str, title: str):
    def deco(fn):
        CHECKS.append(_Check(id, family, title, fn))
        return fn
    return deco


def _key(row: pd.Series, spec_key) -> str:
    return "|".join(str(row[k]) for k in spec_key)


def _fmt(v) -> str:
    if v is None or (isinstance(v, float) and np.isnan(v)) or v is pd.NA:
        return ""
    if isinstance(v, float):
        return f"{v:,.4g}".replace(",", " ")
    return str(v)


# =========================================================================== #
# Complétude
# =========================================================================== #
@check("C01", "complétude", "Champs indispensables manquants")
def missing_required(d: Consolidated, cfg: dict) -> list[Finding]:
    sev_map = cfg.get("missing_field_severity", {})
    out = []
    for name, spec in TABLES.items():
        df = d[name]
        for f in spec.required:
            sev = sev_map.get(f"{name}.{f}", "bloquant")
            for _, r in df[df[f].isna()].iterrows():
                out.append(Finding("C01", "complétude", sev, name, _key(r, spec.key), f"{f} manquant", field=f,
                                   action="Compléter dans le template ou demander au client"))
    return out


@check("C02", "complétude", "Tables de coûts incomplètes pour le périmètre")
def missing_cost_rows(d: Consolidated, cfg: dict) -> list[Finding]:
    out = []
    sites = d["sites"]
    btl_regions = set(sites[sites.site_type == "bottling"].region.dropna())
    qualities = set(d["products"].quality.dropna())
    have = set(map(tuple, d["dry_goods_cost"][["region", "quality"]].astype(str).values))
    for reg in sorted(btl_regions):
        for q in sorted(qualities):
            if (reg, q) not in have:
                out.append(Finding("C02", "complétude", "bloquant", "dry_goods_cost", f"{reg}|{q}",
                                   "Coût dry goods absent pour une région de bottling", action="Compléter le template"))
    # vrac : régions des sites de bottling ; produit fini : régions de bottling et des DC
    dc_regions = set(sites[sites.site_type == "dc"].region.dropna())
    have = set(map(tuple, d["transport_rates"][["region", "flow_type"]].astype(str).values))
    for flow, regions in (("bulk", btl_regions), ("finished", btl_regions | dc_regions)):
        for reg in sorted(regions):
            if (reg, flow) not in have:
                out.append(Finding("C02", "complétude", "bloquant", "transport_rates", f"{reg}|{flow}",
                                   f"Taux de transport {flow} absent pour la région", action="Compléter le template"))
    return out


@check("C03", "complétude", "Sites de bottling sans coût fixe")
def bottling_without_fixed_cost(d: Consolidated, cfg: dict) -> list[Finding]:
    s = d["sites"]
    bad = s[(s.site_type == "bottling") & s.fixed_cost_eur.isna()]
    return [Finding("C03", "complétude", "bloquant", "sites", r.site_id,
                    "Coût fixe absent : l'économie d'une fermeture serait sous-estimée à 0", field="fixed_cost_eur",
                    action="Récupérer le P&L du site") for _, r in bad.iterrows()]


# =========================================================================== #
# Référentiel
# =========================================================================== #
def _ids(d: Consolidated, site_type: str) -> set:
    s = d["sites"]
    return set(s[s.site_type == site_type].site_id.astype(str))


@check("R01", "référentiel", "Produits utilisés absents du référentiel produits")
def products_unknown(d: Consolidated, cfg: dict) -> list[Finding]:
    known = set(d["products"].product_id.astype(str))
    out = []
    for t in ("demand", "baseline_allocation"):
        df = d[t]
        for pid in sorted(set(df.product_id.astype(str)) - known):
            vol = df[df.product_id == pid].bottles.sum()
            out.append(Finding("R01", "référentiel", "bloquant", t, pid,
                               f"Produit absent du référentiel ({vol / 1e6:.2f} M btl concernées)",
                               action="Demander la fiche produit (catégorie, qualité, liquide, distillerie)"))
    return out


@check("R02", "référentiel", "Identifiants pointant vers un référentiel inexistant")
def broken_references(d: Consolidated, cfg: dict) -> list[Finding]:
    out = []
    btl, dst, dcs = _ids(d, "bottling"), _ids(d, "distillery"), _ids(d, "dc")
    mkts = set(d["markets"].market_id.astype(str))
    rules = [("products", "distillery_id", dst, "distillerie"), ("lines", "site_id", btl, "site de bottling"),
             ("markets", "dc_id", dcs, "centre de distribution"), ("baseline_allocation", "site_id", btl, "site de bottling"),
             ("demand", "market_id", mkts, "marché"), ("transport_lanes", "origin_id", btl, "site de bottling"),
             ("transport_lanes", "dest_id", dcs, "centre de distribution")]
    for t, f, ref, label in rules:
        spec = TABLES[t]
        df = d[t]
        bad = df[df[f].notna() & ~df[f].astype(str).isin(ref)]
        for _, r in bad.iterrows():
            out.append(Finding("R02", "référentiel", "bloquant", t, _key(r, spec.key),
                               f"{f} = {r[f]} n'est pas un {label} connu", field=f, value=str(r[f])))
    return out


@check("R03", "référentiel", "Sites de bottling sans ligne déclarée")
def sites_without_lines(d: Consolidated, cfg: dict) -> list[Finding]:
    with_lines = set(d["lines"].site_id.astype(str))
    return [Finding("R03", "référentiel", "alerte", "sites", s, "Site de bottling sans aucune ligne",
                    action="Vérifier le fichier capacités")
            for s in sorted(_ids(d, "bottling") - with_lines)]


# =========================================================================== #
# Cohérence
# =========================================================================== #
@check("K01", "cohérence", "Production baseline ≠ demande, par produit")
def baseline_vs_demand(d: Consolidated, cfg: dict) -> list[Finding]:
    tol = cfg["thresholds"]["baseline_vs_demand_rel"]
    dem = d["demand"].groupby("product_id").bottles.sum(min_count=1)
    base = d["baseline_allocation"].groupby("product_id").bottles.sum(min_count=1)
    out = []
    for pid in sorted(set(dem.index) | set(base.index)):
        a, b = dem.get(pid, np.nan), base.get(pid, np.nan)
        if pd.isna(a) or a == 0:
            out.append(Finding("K01", "cohérence", "alerte", "baseline_allocation", pid,
                               "Produit embouteillé sans demande associée", value=_fmt(b)))
        elif pd.isna(b) or b == 0:
            out.append(Finding("K01", "cohérence", "bloquant", "demand", pid,
                               "Produit vendu sans site de production actuel", value=_fmt(a),
                               action="Retrouver le site d'embouteillage actuel"))
        elif abs(b - a) / a > tol:
            out.append(Finding("K01", "cohérence", "alerte", "baseline_allocation", pid,
                               f"Production {b / 1e6:.2f} M ≠ demande {a / 1e6:.2f} M ({(b / a - 1):+.0%})",
                               action="Vérifier stocks, volumes manquants ou unités"))
    return out


@check("K02", "cohérence", "Production incompatible avec les lignes du site (clair / vieilli)")
def liquid_type_mismatch(d: Consolidated, cfg: dict) -> list[Finding]:
    p = d["products"].set_index("product_id").liquid_type
    lines = d["lines"]
    site_types = lines.groupby("site_id").liquid_type.apply(lambda s: set(s.dropna().astype(str)))
    out = []
    for _, r in d["baseline_allocation"].iterrows():
        lt = p.get(r.product_id)
        if pd.isna(lt) or r.site_id not in site_types.index:
            continue
        if lt not in site_types[r.site_id]:
            out.append(Finding("K02", "cohérence", "alerte", "baseline_allocation", f"{r.product_id}|{r.site_id}",
                               f"Produit {lt} embouteillé sur un site sans ligne {lt}",
                               action="Vérifier le type de liquide du produit ou des lignes"))
    return out


@check("K03", "cohérence", "Production baseline supérieure à la capacité du site")
def site_overload(d: Consolidated, cfg: dict) -> list[Finding]:
    thr = cfg["thresholds"]["capacity_overload"]
    cap = d["lines"].groupby("site_id").capacity_bottles.sum(min_count=1)
    vol = d["baseline_allocation"].groupby("site_id").bottles.sum()
    out = []
    for sid, v in vol.items():
        c = cap.get(sid, np.nan)
        if not pd.isna(c) and c > 0 and v / c > thr:
            out.append(Finding("K03", "cohérence", "alerte", "lines", sid,
                               f"Production {v / 1e6:.1f} M > capacité déclarée {c / 1e6:.1f} M ({v / c:.0%})",
                               action="Capacité sous-estimée ou lignes manquantes"))
    return out


@check("K04", "cohérence", "Sites de bottling actifs sans production")
def idle_sites(d: Consolidated, cfg: dict) -> list[Finding]:
    vol = d["baseline_allocation"].groupby("site_id").bottles.sum()
    s = d["sites"]
    active = s[(s.site_type == "bottling") & (s.is_active.fillna(True))]
    return [Finding("K04", "cohérence", "info", "sites", sid, "Site actif sans volume embouteillé en baseline",
                    action="Site en sommeil ? À confirmer — candidat naturel à la fermeture")
            for sid in active.site_id.astype(str) if vol.get(sid, 0) == 0]


# =========================================================================== #
# Valeurs
# =========================================================================== #
POSITIVE = {"lines": ["capacity_bottles", "base_conversion_cost_eur_per_bottle"], "demand": ["bottles"],
            "baseline_allocation": ["bottles"], "sites": ["fixed_cost_eur", "closure_cost_eur"],
            "dry_goods_cost": ["glass_eur", "carton_eur", "closure_eur", "label_eur"],
            "transport_rates": ["cost_per_km_per_unit"], "transport_lanes": ["cost_per_unit"]}


@check("V01", "valeurs", "Valeurs négatives ou nulles")
def non_positive(d: Consolidated, cfg: dict) -> list[Finding]:
    out = []
    for t, fields in POSITIVE.items():
        spec = TABLES[t]
        for f in fields:
            df = d[t]
            for _, r in df[df[f].notna() & (df[f] <= 0)].iterrows():
                out.append(Finding("V01", "valeurs", "bloquant", t, _key(r, spec.key), f"{f} ≤ 0", field=f,
                                   value=_fmt(r[f])))
    return out


@check("V02", "valeurs", "Valeurs atypiques")
def outliers(d: Consolidated, cfg: dict) -> list[Finding]:
    z_thr = cfg["thresholds"]["outlier_z"]
    lo, hi = cfg["thresholds"]["liters_per_bottle"]
    out = []
    p = d["products"]
    for _, r in p[p.liters_per_bottle.notna() & ~p.liters_per_bottle.between(lo, hi)].iterrows():
        out.append(Finding("V02", "valeurs", "bloquant", "products", r.product_id, "Contenance hors bornes",
                           field="liters_per_bottle", value=_fmt(r.liters_per_bottle)))
    # écart à la médiane sur log, par groupe homogène
    groups = [("lines", "base_conversion_cost_eur_per_bottle", None), ("lines", "capacity_bottles", None),
              ("lines", "fixed_cost_eur", None), ("dry_goods_cost", "glass_eur", "quality"),
              ("sites", "fixed_cost_eur", "site_type")]
    for t, f, by in groups:
        df = d[t][d[t][f].notna() & (d[t][f] > 0)]
        spec = TABLES[t]
        for _, g in (df.groupby(by) if by else [(None, df)]):
            if len(g) < 8:
                continue
            x = np.log(g[f].astype(float))
            mad = np.median(np.abs(x - np.median(x))) * 1.4826
            if mad == 0:
                continue
            z = (x - np.median(x)) / mad
            for i in g.index[np.abs(z) > z_thr]:
                r = df.loc[i]
                out.append(Finding("V02", "valeurs", "alerte", t, _key(r, spec.key),
                                   f"{f} atypique (×{np.exp(x[i] - np.median(x)):.2f} vs médiane)", field=f,
                                   value=_fmt(r[f]), action="Confirmer la valeur avec le client"))
    return out


# =========================================================================== #
# Sources
# =========================================================================== #
@check("S01", "sources", "Contradictions entre sources")
def source_conflicts(d: Consolidated, cfg: dict) -> list[Finding]:
    c = d.controls.get("_conflicts", pd.DataFrame())
    out = []
    for _, r in c.iterrows():
        rel = r.get("rel_diff")
        diff = f" ({float(rel):+.0%})" if pd.notna(rel) else ""
        out.append(Finding("S01", "sources", "alerte", str(r.table), str(r.key),
                           f"{r.field} : {_fmt(r.chosen_value)} retenu ({r.chosen_source}) vs {_fmt(r.other_value)} "
                           f"({r.other_source}){diff}", field=str(r.field),
                           action="Arbitrer la bonne valeur ; corriger la source erronée"))
    return out


@check("S02", "sources", "Anomalies rencontrées pendant l'ingestion")
def ingestion_issues(d: Consolidated, cfg: dict) -> list[Finding]:
    sev = cfg.get("ingestion_issue_severity", {})
    iss = d.controls.get("_issues", pd.DataFrame())
    if iss.empty:
        return []
    iss = iss.fillna("").astype(str)
    iss["_k"] = np.where(iss.key != "", iss.key, iss.value)
    out = []
    for (kind, table, k), g in iss.groupby(["kind", "table", "_k"], sort=True):
        s = sev.get(kind, "alerte")
        if s == "ignore":
            continue
        n = len(g)
        out.append(Finding("S02", "sources", s, table, k,
                           f"{kind} : {g.message.iloc[0]}" + (f" (×{n})" if n > 1 else ""), value=g.value.iloc[0],
                           action=f"Voir {g.ref.iloc[0]}"))
    return out
