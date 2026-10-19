"""Transforme la « vérité » en fichiers tels qu'un client les envoie réellement.

Produit :
- data/raw/*.xlsx|csv            : 7 fichiers client « sales »
- data/templates/*.xlsx          : template de collecte à moitié rempli (contredit parfois le client)
- data/truth/*.csv               : la vérité (réservée aux tests, jamais lue par l'ingestion)
- data/truth/_pollution_manifest.json : liste des défauts injectés volontairement

Chaque défaut injecté est consigné dans le manifeste : les tests (P1) vérifient que
l'ingestion les absorbe ou les signale, et la P2 vérifiera qu'ils sont tous détectés.
"""
from __future__ import annotations

import json
import shutil
import unicodedata
from pathlib import Path

import numpy as np
import pandas as pd

from .truth import COUNTRIES, Truth, build_truth

ROOT = Path(__file__).resolve().parents[1]

ACCENTED = {"Ahus": "Åhus", "Rajamaki": "Rajamäki", "Zielona Gora": "Zielona Góra", "Poznan": "Poznań",
            "Sao Paulo": "São Paulo"}
QUALITY_VARIANTS = {"Original": ["Original", "ORIGINAL", "Orig.", "Standard"],
                    "Premium": ["Premium", "PREMIUM", "Prem.", "Prémium"],
                    "Flavours": ["Flavours", "Flavoured", "Flavors", "Aromatisé"]}
CATEGORY_VARIANTS = {"Whisky": ["Whisky", "Whiskey", "WHISKY"], "Vodka": ["Vodka", "VODKA"], "Gin": ["Gin", "GIN"],
                     "Tequila": ["Tequila", "Tequilla"], "Liqueur": ["Liqueur", "Liqueurs", "Liquor"]}
LIQUID_VARIANTS = {"clair": ["Clair", "Clear", "clear", "white"], "vieilli": ["Vieilli", "Aged", "aged", "brown"]}
REGION_SHEET = {"Europe West": "EMEA", "Europe South": "EMEA", "Europe North": "EMEA", "Europe East": "EMEA",
                "Middle East": "EMEA", "Africa North": "EMEA", "Africa Sub-Saharan": "EMEA",
                "North America": "AMERICAS", "Latin America": "AMERICAS", "Asia South": "APAC",
                "Asia Southeast": "APAC", "Asia East": "APAC", "Asia Central": "APAC", "Oceania": "APAC"}


class Messer:
    def __init__(self, truth: Truth, seed: int = 7):
        self.t = truth
        self.rng = np.random.default_rng(seed)
        self.manifest: dict[str, object] = {}

    # ------------------------------------------------------------------ #
    def pick(self, options, p=None):
        return options[self.rng.choice(len(options), p=p)]

    def site_label(self, site_id: str) -> str:
        s = self.t.sites.set_index("site_id").loc[site_id]
        city = ACCENTED.get(s.city, s.city) if self.rng.random() < 0.7 else s.city
        if s.site_type == "distillery":
            return self.pick([f"Arventis {city} Distillery", city, f"{city.upper()} DIST.", f"Distillerie {city}"])
        if s.site_type == "dc":
            return self.pick([f"DC {city}", f"{city} DC", f"Entrepôt {city}", f"Arventis DC {city}"])
        return self.pick([f"Arventis {city}", f"ARVENTIS - {city.upper()}", f"{city} Bottling", f"Usine de {city}",
                          f"{city} plant", f"Arv. {city}"])

    def product_code(self, pid: str) -> str:
        r = self.rng.random()
        if r < 0.08:
            return pid.lower().replace("_", "-")
        if r < 0.13:
            return f" {pid} "
        return pid

    def lpb(self, pid: str) -> float:
        return float(self.t.products.set_index("product_id").liters_per_bottle.get(pid, 0.75))

    def to_unit(self, bottles: float, pid: str, units=("btl", "cs9L", "hl"), p=(0.6, 0.25, 0.15)):
        u = self.pick(list(units), p=list(p))
        if u == "btl":
            return float(bottles), u
        liters = bottles * self.lpb(pid)
        return (round(liters / 9, 1), u) if u == "cs9L" else (round(liters / 100, 2), u)

    # ------------------------------------------------------------------ #
    def volumes_file(self) -> dict[str, pd.DataFrame]:
        b = self.t.baseline_allocation.merge(self.t.sites[["site_id", "region"]], on="site_id")
        prods = self.t.products.set_index("product_id")
        # 3 % des produits absents du référentiel → libellé générique
        sheets: dict[str, list] = {"EMEA": [], "AMERICAS": [], "APAC": []}
        missing_vol, dup_keys = [], []
        site_names = {sid: self.site_label(sid) for sid in b.site_id.unique()}
        for _, r in b.iterrows():
            vol, unit = self.to_unit(r.bottles, r.product_id)
            if self.rng.random() < 0.02:
                vol = np.nan
                missing_vol.append([r.product_id, r.site_id])
            # un site sur 6 est saisi avec deux libellés différents selon les lignes
            name = site_names[r.site_id] if self.rng.random() < 0.85 else self.site_label(r.site_id)
            p = prods.loc[r.product_id]
            row = {"Site": name, "Code article": self.product_code(r.product_id),
                   "Libellé article": f"{p.brand} {p.quality}", "Volume": vol, "Unité": unit}
            sheets[REGION_SHEET[r.region]].append(row)
            if self.rng.random() < 0.02:
                sheets[REGION_SHEET[r.region]].append(dict(row))
                dup_keys.append([r.product_id, r.site_id])
        out = {}
        for sh, rows in sheets.items():
            df = pd.DataFrame(rows)
            total = pd.DataFrame([{"Site": "TOTAL " + sh, "Code article": "", "Libellé article": "",
                                   "Volume": df.Volume.sum(), "Unité": "mix"}])
            out[sh] = pd.concat([df, total], ignore_index=True)
        self.manifest["volumes"] = dict(missing_volume=missing_vol, exact_duplicates=dup_keys,
                                        total_rows=3, title_rows=3)
        return out

    def pnl_file(self) -> dict[str, pd.DataFrame]:
        btl = self.t.sites[self.t.sites.site_type == "bottling"]
        drop = list(self.rng.choice(btl.site_id, 4, replace=False))
        eu, row = [], []
        alias_site = btl[btl.city == "Kilmarnock"].site_id.iloc[0]
        for _, s in btl.iterrows():
            if s.site_id in drop:
                continue
            name = "KMK" if s.site_id == alias_site else self.site_label(s.site_id)
            if REGION_SHEET[s.region] == "EMEA" and s.country not in ("ZA", "KE", "NG"):
                eu.append({"Site": name, "Pays": s.country, "Coûts fixes": s.fixed_cost_eur})
            else:  # reste du monde : en k€ et en négatif (convention comptable)
                row.append({"Site": name, "Pays": s.country, "Coûts fixes": -round(s.fixed_cost_eur / 1000, 1)})
        self.manifest["pnl"] = dict(missing_sites=drop, unresolvable_alias={"KMK": alias_site},
                                    sheet_units={"Europe (EUR)": "EUR", "RoW (kEUR)": "kEUR"},
                                    negative_sign_sheet="RoW (kEUR)")
        return {"Europe (EUR)": pd.DataFrame(eu), "RoW (kEUR)": pd.DataFrame(row)}

    def referential_file(self) -> pd.DataFrame:
        p = self.t.products
        absent = list(self.rng.choice(p.product_id, int(len(p) * 0.03), replace=False))
        blank_liquid, blank_lpb = [], []
        rows = []
        for _, r in p.iterrows():
            if r.product_id in absent:
                continue
            liquid = self.pick(LIQUID_VARIANTS[r.liquid_type])
            if self.rng.random() < 0.10:
                liquid = None
                blank_liquid.append(r.product_id)
            l = r.liters_per_bottle
            fmt = self.pick([f"{l:.2f}".replace(".", ","), f"{round(l * 100)}cl", f"{round(l * 1000)} ml", f"{l:.2f} L"])
            if self.rng.random() < 0.06:
                fmt = None
                blank_lpb.append(r.product_id)
            rows.append({"Code article": self.product_code(r.product_id), "Marque": r.brand,
                         "Qualité": self.pick(QUALITY_VARIANTS[r.quality]),
                         "Catégorie": self.pick(CATEGORY_VARIANTS[r.category]), "Type de liquide": liquid,
                         "Distillerie": self.site_label(r.distillery_id), "Contenance moyenne": fmt,
                         "Tag origine": r.origin_tag or None})
        self.manifest["referential"] = dict(absent_products=absent, blank_liquid_type=blank_liquid,
                                            blank_liters_per_bottle=blank_lpb)
        return pd.DataFrame(rows)

    def sales_file(self) -> pd.DataFrame:
        d = self.t.demand.copy()
        cty = COUNTRIES.set_index("iso2")
        rows, missing, returns = [], [], []
        for _, r in d.iterrows():
            iso = r.market_id[4:]
            c = cty.loc[iso]
            pays = self.pick([iso, c.iso3, c.name_en, c.name_fr, c.name_en.upper()], p=[0.3, 0.2, 0.2, 0.2, 0.1])
            bottles = r.bottles
            if self.rng.random() < 0.01 and bottles > 5000:  # retours clients en ligne séparée
                ret = int(bottles * 0.05)
                rows.append({"Pays": pays, "Article": self.product_code(r.product_id), "Volume": -ret, "Unité": "btl"})
                returns.append([r.product_id, r.market_id])
                bottles += ret
            vol, unit = self.to_unit(bottles, r.product_id, units=("btl", "cs9L"), p=(0.7, 0.3))
            if self.rng.random() < 0.02:
                vol = np.nan
                missing.append([r.product_id, r.market_id])
            rows.append({"Pays": pays, "Article": self.product_code(r.product_id), "Volume": vol, "Unité": unit})
        df = pd.DataFrame(rows)
        # sous-totaux par pays insérés au milieu (copier-coller d'un TCD)
        sub_idx = self.rng.choice(len(df), 20, replace=False)
        subs = pd.DataFrame([{"Pays": f"Sous-total {df.Pays.iloc[i]}", "Article": "", "Volume": 99999.0, "Unité": ""}
                             for i in sub_idx])
        df = pd.concat([df, subs]).sample(frac=1.0, random_state=3).reset_index(drop=True)
        # un pays hors référentiel
        extra = pd.DataFrame([{"Pays": "Kosovo", "Article": "PRD_0001", "Volume": 1200.0, "Unité": "btl"}])
        df = pd.concat([df, extra], ignore_index=True)
        self.manifest["sales"] = dict(missing_volume=missing, return_rows=returns, subtotal_rows=20,
                                      unknown_countries=["Kosovo"], separator=";", decimal=",")
        return df

    def capacities_file(self) -> pd.DataFrame:
        rows, by_rate, blank_liquid, blank_fc = [], [], [], []
        for _, l in self.t.lines.iterrows():
            n = l.line_id.split("_L")[-1]
            row = {"Site": self.site_label(l.site_id), "Ligne": self.pick([f"L{n}", f"Ligne {n}", f"Line {n}"]),
                   "Type liquide": self.pick(LIQUID_VARIANTS[l.liquid_type]),
                   "Cadence (btl/h)": None, "Heures/an": None, "Capacité annuelle (btl)": l.capacity_bottles,
                   "Coût fixe ligne (k€)": round(l.fixed_cost_eur / 1000, 1)}
            if self.rng.random() < 0.4:
                hours = int(self.rng.integers(5000, 6500))
                row.update({"Cadence (btl/h)": int(round(l.capacity_bottles / hours)), "Heures/an": hours,
                            "Capacité annuelle (btl)": None})
                by_rate.append(l.line_id)
            if self.rng.random() < 0.03:
                row["Type liquide"] = None
                blank_liquid.append(l.line_id)
            if self.rng.random() < 0.05:
                row["Coût fixe ligne (k€)"] = None
                blank_fc.append(l.line_id)
            rows.append(row)
        self.manifest["capacities"] = dict(capacity_from_rate=by_rate, blank_liquid_type=blank_liquid,
                                           blank_fixed_cost=blank_fc)
        return pd.DataFrame(rows)

    def logistics_file(self) -> dict[str, pd.DataFrame]:
        tr = self.t.transport_rates
        regions = sorted(tr.region.unique())
        dropped = list(self.rng.choice(regions, 3, replace=False))
        rows, hl_regions = [], []
        for _, r in tr.iterrows():
            if r.region in dropped:
                continue
            if r.flow_type == "bulk" and self.rng.random() < 0.5:
                rows.append({"Région": r.region, "Flux": "Vrac", "Taux": round(r.cost_per_km_per_unit * 100, 5),
                             "Unité": "€/hl/km"})
                hl_regions.append(r.region)
            else:
                rows.append({"Région": r.region, "Flux": "Vrac" if r.flow_type == "bulk" else "PF",
                             "Taux": r.cost_per_km_per_unit,
                             "Unité": "€/L/km" if r.flow_type == "bulk" else "€/btl/km"})
        lanes = [{"Origine": self.site_label(r.origin_id), "Destination": self.site_label(r.dest_id),
                  "Flux": "PF", "Coût unitaire (€/btl)": r.cost_per_unit} for _, r in self.t.transport_lanes.iterrows()]
        self.manifest["logistics"] = dict(missing_rate_regions=dropped, bulk_in_hl_regions=hl_regions)
        return {"Taux_km": pd.DataFrame(rows), "Lanes": pd.DataFrame(lanes)}

    def dry_goods_file(self) -> pd.DataFrame:
        dg = self.t.dry_goods_cost
        keep = self.rng.random(len(dg)) > 0.15
        out = dg[keep].rename(columns={"region": "Région", "quality": "Qualité", "glass_eur": "Verre",
                                       "carton_eur": "Carton", "closure_eur": "Bouchon", "label_eur": "Etiquette"})
        self.manifest["dry_goods"] = dict(missing_rows=dg[~keep][["region", "quality"]].values.tolist())
        return out

    # ------------------------------------------------------------------ #
    def template(self) -> dict[str, pd.DataFrame]:
        t, rng = self.t, self.rng
        conflicts = []
        sites = t.sites.copy()
        btl = sites.site_type == "bottling"
        keep_fc = rng.random(len(sites)) < 0.5
        sites.loc[~keep_fc | ~btl, "fixed_cost_eur"] = np.nan
        for i in sites[keep_fc & btl].index:
            if rng.random() < 0.25:  # chiffre du template ≠ P&L client
                sites.loc[i, "fixed_cost_eur"] = round(sites.loc[i, "fixed_cost_eur"] * 1.12, -3)
                conflicts.append(["sites", sites.loc[i, "site_id"], "fixed_cost_eur"])
        sites.loc[rng.random(len(sites)) > 0.7, "closure_cost_eur"] = np.nan

        lines = t.lines.copy()
        lines.loc[rng.random(len(lines)) > 0.30, "liquid_type"] = None
        cap_keep = rng.random(len(lines)) < 0.25
        lines.loc[~cap_keep, "capacity_bottles"] = np.nan
        for i in lines[cap_keep].index:
            if rng.random() < 0.3:
                lines.loc[i, "capacity_bottles"] = round(lines.loc[i, "capacity_bottles"] * 0.85, -5)
                conflicts.append(["lines", lines.loc[i, "line_id"], "capacity_bottles"])
        lines.loc[rng.random(len(lines)) > 0.20, "fixed_cost_eur"] = np.nan
        missing_conv = rng.random(len(lines)) > 0.85
        lines.loc[missing_conv, "base_conversion_cost_eur_per_bottle"] = np.nan

        dg = t.dry_goods_cost.copy()
        dg = dg[rng.random(len(dg)) < 0.4].copy()
        for i in dg.index:
            if rng.random() < 0.2:
                dg.loc[i, "glass_eur"] = round(dg.loc[i, "glass_eur"] * 1.2, 3)
                conflicts.append(["dry_goods_cost", f"{dg.loc[i, 'region']}|{dg.loc[i, 'quality']}", "glass_eur"])
        tr = t.transport_rates[rng.random(len(t.transport_rates)) < 0.5].copy()

        self.manifest["template"] = dict(
            conflicts=conflicts,
            lines_missing_conversion_cost=t.lines.line_id[missing_conv].tolist())
        readme = pd.DataFrame({"Consigne": [
            "Template de collecte — Maison Arventis Spirits (données fictives)",
            "Un onglet par table cible. Les colonnes respectent le schéma consolidé (docs/specs/00_cadrage.md).",
            "Laisser vide si inconnu : ne jamais saisir 0 pour une donnée manquante.",
            "Le référentiel des sites (onglet sites) est la base des identifiants : BTL_xxx, DST_xxx, DC_xxx.",
        ]})
        empty_products = pd.DataFrame(columns=["product_id", "brand", "quality", "category", "liquid_type",
                                               "distillery_id", "liters_per_bottle", "complexity_coef", "origin_tag"])
        return {"_LISEZMOI": readme, "sites": sites.drop(columns=[]), "lines": lines, "products": empty_products,
                "markets": t.markets, "dry_goods_cost": dg, "transport_rates": tr,
                "capex_catalog": t.capex_catalog, "copackers": t.copackers, "parameters": t.parameters}


def _write_excel(path: Path, sheets: dict[str, pd.DataFrame], title: str | None = None):
    with pd.ExcelWriter(path, engine="openpyxl") as xw:
        for name, df in sheets.items():
            start = 3 if title else 0
            df.to_excel(xw, sheet_name=name, index=False, startrow=start)
            if title:
                ws = xw.sheets[name]
                ws.cell(row=1, column=1, value=title)
                ws.cell(row=2, column=1, value="Source : extraction manuelle, non auditée")


def generate(seed: int = 42, out_root: Path = ROOT / "data") -> dict:
    truth = build_truth(seed)
    m = Messer(truth)
    raw, tpl, tru = out_root / "raw", out_root / "templates", out_root / "truth"
    for d in (raw, tpl, tru):
        if d.exists():
            shutil.rmtree(d)
        d.mkdir(parents=True)

    _write_excel(raw / "01_Volumes_embouteillage_FY25.xlsx", m.volumes_file(),
                 title="Arventis Spirits — Volumes embouteillés FY2025")
    _write_excel(raw / "02_PnL_sites_FY25.xlsx", m.pnl_file())
    _write_excel(raw / "03_Referentiel_produits.xlsx", {"Référentiel": m.referential_file()})
    m.sales_file().to_csv(raw / "04_Ventes_marches_FY25.csv", sep=";", decimal=",", index=False,
                          encoding="utf-8-sig")
    _write_excel(raw / "05_Capacites_lignes.xlsx", {"Capacités": m.capacities_file()})
    _write_excel(raw / "06_Couts_logistique.xlsx", m.logistics_file())
    _write_excel(raw / "07_Couts_dry_goods.xlsx", {"Dry goods": m.dry_goods_file()})
    _write_excel(tpl / "Template_collecte_partiel.xlsx", m.template())

    for name, df in {**truth.tables(), "line_baseline": truth.line_baseline}.items():
        df.to_csv(tru / f"{name}.csv", index=False)
    (tru / "_pollution_manifest.json").write_text(json.dumps(m.manifest, indent=1, ensure_ascii=False,
                                                             default=str), encoding="utf-8")
    (tru / "README.md").write_text(
        "# Vérité (données propres)\n\nRéservé aux tests. **L'ingestion ne doit jamais lire ce dossier.**\n"
        "`_pollution_manifest.json` liste les défauts injectés dans `data/raw` et `data/templates`.\n",
        encoding="utf-8")
    return m.manifest


if __name__ == "__main__":
    man = generate()
    print("Fichiers générés dans data/raw, data/templates, data/truth")
    for k, v in man.items():
        print(f"  {k}: " + ", ".join(f"{kk}={len(vv) if isinstance(vv, (list, dict)) else vv}" for kk, vv in v.items()))
