"""Turns the "truth" into files as a client actually sends them.

Produces:
- data/raw/*.xlsx|csv                 : 7 "messy" client files
- data/templates/*.xlsx               : half-filled data-collection template (sometimes contradicts the client)
- data/truth/*.csv                    : the truth (tests only, never read by ingestion)
- data/truth/_pollution_manifest.json : list of the defects injected on purpose

Every injected defect is recorded in the manifest: the P1 tests check that ingestion
absorbs or flags it, and the P2 tests check that quality control detects it.

Some values deliberately mix languages (e.g. "Aromatisé", "Vieilli", French country names):
real client files often do, and the ingestion vocabulary has to cope with it.
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import numpy as np
import pandas as pd

from backend.paths import data_dir, sub

from .truth import COUNTRIES, Truth, build_truth

ROOT = Path(__file__).resolve().parents[1]

ACCENTED = {"Malmo": "Malmö", "Tepatitlan": "Tepatitlán",
            "Angouleme": "Angoulême", "Leon": "León"}
QUALITY_VARIANTS = {"Original": ["Original", "ORIGINAL", "Orig.", "Standard"],
                    "Premium": ["Premium", "PREMIUM", "Prem.", "Prémium"],
                    "Flavours": ["Flavours", "Flavoured", "Flavors", "Aromatisé"]}
CATEGORY_VARIANTS = {"Whisky": ["Whisky", "Whiskey", "WHISKY"], "Vodka": ["Vodka", "VODKA"], "Gin": ["Gin", "GIN"],
                     "Tequila": ["Tequila", "Tequilla"], "Liqueur": ["Liqueur", "Liqueurs", "Liquor"],
                     "Cognac": ["Cognac", "COGNAC"]}
LIQUID_VARIANTS = {"clear": ["Clear", "Crystal", "white", "Clair"], "aged": ["Aged", "Gold", "brown", "Vieilli"]}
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
            return self.pick([f"Arventis {city} Distillery", city, f"{city.upper()} DIST.", f"{city} distillery"])
        if s.site_type == "dc":
            return self.pick([f"DC {city}", f"{city} DC", f"{city} Warehouse", f"Arventis DC {city}"])
        return self.pick([f"Arventis {city}", f"ARVENTIS - {city.upper()}", f"{city} Bottling", f"{city} Plant",
                          f"{city} site", f"Arv. {city}"])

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
        sheets: dict[str, list] = {"EMEA": [], "AMERICAS": [], "APAC": []}
        missing_vol, dup_keys = [], []
        site_names = {sid: self.site_label(sid) for sid in b.site_id.unique()}
        for _, r in b.iterrows():
            vol, unit = self.to_unit(r.bottles, r.product_id)
            if self.rng.random() < 0.02:
                vol = np.nan
                missing_vol.append([r.product_id, r.site_id])
            # some rows use a different label for the same site
            name = site_names[r.site_id] if self.rng.random() < 0.85 else self.site_label(r.site_id)
            p = prods.loc[r.product_id]
            row = {"Site": name, "Item code": self.product_code(r.product_id),
                   "Item description": f"{p.brand} {p.quality}", "Volume": vol, "Unit": unit}
            sheets[REGION_SHEET[r.region]].append(row)
            if self.rng.random() < 0.02:
                sheets[REGION_SHEET[r.region]].append(dict(row))
                dup_keys.append([r.product_id, r.site_id])
        out = {}
        for sh, rows in sheets.items():
            df = pd.DataFrame(rows)
            total = pd.DataFrame([{"Site": "TOTAL " + sh, "Item code": "", "Item description": "",
                                   "Volume": df.Volume.sum(), "Unit": "mix"}])
            out[sh] = pd.concat([df, total], ignore_index=True)
        self.manifest["volumes"] = dict(missing_volume=missing_vol, exact_duplicates=dup_keys,
                                        total_rows=3, title_rows=3)
        return out

    def pnl_file(self) -> dict[str, pd.DataFrame]:
        btl = self.t.sites[self.t.sites.site_type == "bottling"]
        drop = list(self.rng.choice(btl.site_id, 4, replace=False))
        eu, row = [], []
        alias_site = btl[btl.city == "Perth"].site_id.iloc[0]
        for _, s in btl.iterrows():
            if s.site_id in drop:
                continue
            name = "PTH" if s.site_id == alias_site else self.site_label(s.site_id)
            if REGION_SHEET[s.region] == "EMEA" and s.country not in ("ZA", "KE", "NG"):
                eu.append({"Site": name, "Country": s.country, "Fixed costs": s.fixed_cost_eur})
            else:  # rest of world: in kEUR and negative (accounting sign convention)
                row.append({"Site": name, "Country": s.country, "Fixed costs": -round(s.fixed_cost_eur / 1000, 1)})
        self.manifest["pnl"] = dict(missing_sites=drop, unresolvable_alias={"PTH": alias_site},
                                    sheet_units={"Europe (EUR)": "EUR", "RoW (kEUR)": "kEUR"},
                                    negative_sign_sheet="RoW (kEUR)")
        return {"Europe (EUR)": pd.DataFrame(eu), "RoW (kEUR)": pd.DataFrame(row)}

    def product_master_file(self) -> pd.DataFrame:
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
            rows.append({"Item code": self.product_code(r.product_id), "Brand": r.brand,
                         "Quality": self.pick(QUALITY_VARIANTS[r.quality]),
                         "Category": self.pick(CATEGORY_VARIANTS[r.category]), "Liquid type": liquid,
                         "Distillery": self.site_label(r.distillery_id), "Avg bottle size": fmt,
                         "Origin tag": r.origin_tag or None})
        self.manifest["product_master"] = dict(absent_products=absent, blank_liquid_type=blank_liquid,
                                               blank_liters_per_bottle=blank_lpb)
        return pd.DataFrame(rows)

    def sales_file(self) -> pd.DataFrame:
        d = self.t.demand.copy()
        cty = COUNTRIES.set_index("iso2")
        rows, missing, returns = [], [], []
        for _, r in d.iterrows():
            iso = r.market_id[4:]
            c = cty.loc[iso]
            country = self.pick([iso, c.iso3, c.name_en, c.name_fr, c.name_en.upper()], p=[0.3, 0.2, 0.2, 0.2, 0.1])
            bottles = r.bottles
            if self.rng.random() < 0.01 and bottles > 5000:  # customer returns booked on a separate row
                ret = int(bottles * 0.05)
                rows.append({"Country": country, "Item": self.product_code(r.product_id), "Volume": -ret, "Unit": "btl"})
                returns.append([r.product_id, r.market_id])
                bottles += ret
            vol, unit = self.to_unit(bottles, r.product_id, units=("btl", "cs9L"), p=(0.7, 0.3))
            if self.rng.random() < 0.02:
                vol = np.nan
                missing.append([r.product_id, r.market_id])
            rows.append({"Country": country, "Item": self.product_code(r.product_id), "Volume": vol, "Unit": unit})
        df = pd.DataFrame(rows)
        # per-country subtotals pasted in the middle (copy-paste from a pivot table)
        sub_idx = self.rng.choice(len(df), 20, replace=False)
        subs = pd.DataFrame([{"Country": f"Subtotal {df.Country.iloc[i]}", "Item": "", "Volume": 99999.0, "Unit": ""}
                             for i in sub_idx])
        df = pd.concat([df, subs]).sample(frac=1.0, random_state=3).reset_index(drop=True)
        # a country outside the country master
        extra = pd.DataFrame([{"Country": "Kosovo", "Item": "PRD_0001", "Volume": 1200.0, "Unit": "btl"}])
        df = pd.concat([df, extra], ignore_index=True)
        self.manifest["sales"] = dict(missing_volume=missing, return_rows=returns, subtotal_rows=20,
                                      unknown_countries=["Kosovo"], separator=";", decimal=",")
        return df

    def capacities_file(self) -> pd.DataFrame:
        rows, by_rate, blank_liquid, blank_fc = [], [], [], []
        for _, l in self.t.lines.iterrows():
            n = l.line_id.split("_L")[-1]
            row = {"Site": self.site_label(l.site_id), "Line": self.pick([f"L{n}", f"Line {n}", f"Ln {n}"]),
                   "Liquid type": self.pick(LIQUID_VARIANTS[l.liquid_type]),
                   "Speed (btl/h)": None, "Hours/year": None, "Annual capacity (btl)": l.capacity_bottles,
                   "Line fixed cost (kEUR)": round(l.fixed_cost_eur / 1000, 1)}
            if self.rng.random() < 0.4:
                hours = int(self.rng.integers(5000, 6500))
                row.update({"Speed (btl/h)": int(round(l.capacity_bottles / hours)), "Hours/year": hours,
                            "Annual capacity (btl)": None})
                by_rate.append(l.line_id)
            if self.rng.random() < 0.03:
                row["Liquid type"] = None
                blank_liquid.append(l.line_id)
            if self.rng.random() < 0.05:
                row["Line fixed cost (kEUR)"] = None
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
                rows.append({"Region": r.region, "Flow": "Bulk", "Rate": round(r.cost_per_km_per_unit * 100, 5),
                             "Unit": "€/hl/km"})
                hl_regions.append(r.region)
            else:
                rows.append({"Region": r.region, "Flow": "Bulk" if r.flow_type == "bulk" else "FG",
                             "Rate": r.cost_per_km_per_unit,
                             "Unit": "€/L/km" if r.flow_type == "bulk" else "€/btl/km"})
        lanes = [{"Origin": self.site_label(r.origin_id), "Destination": self.site_label(r.dest_id),
                  "Flow": "FG", "Unit cost (EUR/btl)": r.cost_per_unit} for _, r in self.t.transport_lanes.iterrows()]
        self.manifest["logistics"] = dict(missing_rate_regions=dropped, bulk_in_hl_regions=hl_regions)
        return {"Rates_per_km": pd.DataFrame(rows), "Lanes": pd.DataFrame(lanes)}

    def dry_goods_file(self) -> pd.DataFrame:
        dg = self.t.dry_goods_cost
        keep = self.rng.random(len(dg)) > 0.15
        out = dg[keep].rename(columns={"region": "Region", "quality": "Quality", "glass_eur": "Glass",
                                       "carton_eur": "Carton", "closure_eur": "Closure", "label_eur": "Label"})
        self.manifest["dry_goods"] = dict(missing_rows=dg[~keep][["region", "quality"]].values.tolist())
        return out

    # ------------------------------------------------------------------ #
    def template(self) -> dict[str, pd.DataFrame]:
        t, rng = self.t, self.rng
        conflicts = []
        sites = t.sites.copy()
        btl = sites.site_type == "bottling"
        keep_fc = rng.random(len(sites)) < 0.5
        sites.loc[~keep_fc & btl, "fixed_cost_eur"] = np.nan   # DC costs stay in the template (DC layer)
        for i in sites[keep_fc & btl].index:
            if rng.random() < 0.25:  # template figure ≠ client P&L
                sites.loc[i, "fixed_cost_eur"] = round(sites.loc[i, "fixed_cost_eur"] * 1.12, -3)
                conflicts.append(["sites", sites.loc[i, "site_id"], "fixed_cost_eur"])
        blank = rng.random(len(sites)) > 0.7
        sites.loc[blank & (sites.site_type == "bottling").to_numpy(), "closure_cost_eur"] = np.nan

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
        lines.loc[missing_conv, "variable_conversion_cost_eur_per_bottle"] = np.nan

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
        readme = pd.DataFrame({"Instructions": [
            "Data-collection template — Maison Arventis Spirits (fictional data)",
            "One sheet per target table. Columns follow the consolidated schema (docs/specs/00_scoping.md).",
            "Leave blank when unknown: never enter 0 for missing data.",
            "The site master (sites sheet) defines the identifiers: BTL_xxx, DST_xxx, DC_xxx.",
        ]})
        empty_products = pd.DataFrame(columns=["product_id", "brand", "quality", "category", "liquid_type",
                                               "distillery_id", "liters_per_bottle", "complexity_coef", "origin_tag"])
        return {"_README": readme, "sites": sites, "lines": lines, "products": empty_products,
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
                ws.cell(row=2, column=1, value="Source: manual extract, not audited")


DEMO_RAW_FILES = {"01_Bottling_volumes_FY25.xlsx", "02_Site_PnL_FY25.xlsx", "03_Product_master.xlsx",
                  "04_Market_sales_FY25.csv", "05_Line_capacities.xlsx", "06_Logistics_costs.xlsx",
                  "07_Dry_goods_costs.xlsx", "08_Client_answers_round2.xlsx"}
DEMO_MARKER = ".demo_data"


class ClientDataPresent(RuntimeError):
    """The target data folder holds files that are not demo files: demo data is never written over them."""


def check_safe_target(out_root: Path) -> None:
    """Refuses to (re)generate the demo data in a data folder that holds client files (the demo generator wipes
    raw/, templates/ and truth/). A folder is safe when it has no raw file, only demo file names, or the marker
    written by a previous demo generation."""
    raw = sub(Path(out_root), "raw")
    if (Path(out_root) / DEMO_MARKER).exists() or not raw.exists():
        return
    other = sorted(f.name for f in raw.iterdir() if not f.name.startswith(".") and f.name not in DEMO_RAW_FILES)
    if other:
        raise ClientDataPresent(
            f"{raw} holds files that are not demo files ({', '.join(other[:5])}{', ...' if len(other) > 5 else ''}): "
            "the demo data is never generated over client data. Point FOOTPRINT_DATA_DIR to an empty folder, "
            "or run the data pipeline on the client files instead.")


def generate(seed: int = 42, out_root: Path | None = None) -> dict:
    out_root = Path(out_root) if out_root is not None else data_dir()
    check_safe_target(out_root)
    truth = build_truth(seed)
    m = Messer(truth)
    raw, tpl, tru = sub(out_root, "raw"), sub(out_root, "templates"), sub(out_root, "truth")
    for d in (raw, tpl, tru):
        if d.exists():
            shutil.rmtree(d)
        d.mkdir(parents=True)
    (out_root / DEMO_MARKER).write_text("Fictional demo data (demo_data_generator). Safe to regenerate.\n",
                                        encoding="utf-8")

    _write_excel(raw / "01_Bottling_volumes_FY25.xlsx", m.volumes_file(),
                 title="Arventis Spirits — Bottled volumes FY2025")
    _write_excel(raw / "02_Site_PnL_FY25.xlsx", m.pnl_file())
    _write_excel(raw / "03_Product_master.xlsx", {"Products": m.product_master_file()})
    m.sales_file().to_csv(raw / "04_Market_sales_FY25.csv", sep=";", decimal=",", index=False,
                          encoding="utf-8-sig")
    _write_excel(raw / "05_Line_capacities.xlsx", {"Capacities": m.capacities_file()})
    _write_excel(raw / "06_Logistics_costs.xlsx", m.logistics_file())
    _write_excel(raw / "07_Dry_goods_costs.xlsx", {"Dry goods": m.dry_goods_file()})
    _write_excel(tpl / "Data_collection_template_partial.xlsx", m.template())

    for name, df in {**truth.tables(), "line_baseline": truth.line_baseline}.items():
        df.to_csv(tru / f"{name}.csv", index=False)
    (tru / "_pollution_manifest.json").write_text(json.dumps(m.manifest, indent=1, ensure_ascii=False,
                                                             default=str), encoding="utf-8")
    (tru / "README.md").write_text(
        "# Truth (clean data)\n\nTests only. **Ingestion must never read this folder.**\n"
        "`_pollution_manifest.json` lists the defects injected into `data/raw` and `data/templates`.\n",
        encoding="utf-8")
    return m.manifest


if __name__ == "__main__":
    try:
        man = generate()
    except ClientDataPresent as e:
        raise SystemExit(f"STOP: {e}") from None
    print(f"Files generated in {data_dir()}: raw/, templates/, truth/")
    for k, v in man.items():
        print(f"  {k}: " + ", ".join(f"{kk}={len(vv) if isinstance(vv, (list, dict)) else vv}" for kk, vv in v.items()))
