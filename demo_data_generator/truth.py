"""Generation of the fictional "truth" dataset (clean and internally consistent).

Fictional group: Maison Arventis Spirits. No real brand, no real site.
The truth is the test reference: ingestion must recover it from the "messy"
client files produced by `messy.py`.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
COUNTRIES = pd.read_csv(ROOT / "config" / "reference" / "countries.csv", keep_default_na=False)

QUALITIES = ["Original", "Premium", "Flavours"]
CATEGORIES = ["Whisky", "Vodka", "Gin", "Tequila", "Liqueur", "Cognac"]


def haversine_km(lat1, lon1, lat2, lon2):
    lat1, lon1, lat2, lon2 = map(np.radians, (lat1, lon1, lat2, lon2))
    a = np.sin((lat2 - lat1) / 2) ** 2 + np.cos(lat1) * np.cos(lat2) * np.sin((lon2 - lon1) / 2) ** 2
    return 6371.0 * 2 * np.arcsin(np.sqrt(a))


# --------------------------------------------------------------------------- #
# Fictional geography (generic real cities, invented sites — not modelled on any real company network)
# --------------------------------------------------------------------------- #
# (city, iso2, lat, lon, n_lines, share of "aged" lines)
BOTTLING = [
    ("Stirling", "GB", 56.12, -3.94, 5, 1.0), ("Perth", "GB", 56.40, -3.43, 4, 1.0),
    ("Dundee", "GB", 56.46, -2.97, 4, 0.75), ("Inverness", "GB", 57.48, -4.22, 2, 1.0),
    ("Reading", "GB", 51.45, -0.97, 3, 0.0), ("Leeds", "GB", 53.80, -1.55, 3, 0.34),
    ("Galway", "IE", 53.27, -9.05, 3, 0.67), ("Limerick", "IE", 52.66, -8.63, 2, 0.5),
    ("Tours", "FR", 47.39, 0.69, 3, 0.34), ("Angouleme", "FR", 45.65, 0.16, 4, 1.0),
    ("Lyon", "FR", 45.76, 4.84, 2, 0.0), ("Utrecht", "NL", 52.09, 5.12, 3, 0.34),
    ("Hanover", "DE", 52.37, 9.73, 2, 0.5), ("Bologna", "IT", 44.49, 11.34, 3, 0.34),
    ("Verona", "IT", 45.44, 10.99, 2, 0.0), ("Zaragoza", "ES", 41.65, -0.89, 2, 0.5),
    ("Lodz", "PL", 51.76, 19.46, 4, 0.0), ("Wroclaw", "PL", 51.11, 17.03, 2, 0.0),
    ("Malmo", "SE", 55.60, 13.00, 3, 0.0), ("Tampere", "FI", 61.50, 23.76, 2, 0.0),
    ("Lexington", "US", 38.04, -84.50, 4, 1.0), ("Indianapolis", "US", 39.77, -86.16, 4, 0.5),
    ("Atlanta", "US", 33.75, -84.39, 3, 0.34), ("Phoenix", "US", 33.45, -112.07, 3, 0.34),
    ("Winnipeg", "CA", 49.90, -97.14, 2, 1.0), ("Zapopan", "MX", 20.72, -103.39, 4, 0.5),
    ("Tepatitlan", "MX", 20.82, -102.76, 3, 0.67), ("Leon", "MX", 21.12, -101.68, 3, 0.34),
    ("Curitiba", "BR", -25.43, -49.27, 3, 0.34), ("Hyderabad", "IN", 17.39, 78.49, 4, 0.75),
    ("Pune", "IN", 18.52, 73.86, 3, 0.67), ("Brisbane", "AU", -27.47, 153.03, 3, 0.34),
    ("Durban", "ZA", -29.86, 31.02, 2, 0.5), ("Mombasa", "KE", -4.04, 39.67, 2, 0.5),
    ("Abuja", "NG", 9.08, 7.40, 2, 0.5),
]

# (code, city, iso2, lat, lon, specialities)
DISTILLERIES = [
    ("DST_001", "Speyside", "GB", 57.48, -3.20, {"scotch_single_malt", "scotch_blend"}),
    ("DST_002", "Islay", "GB", 55.75, -6.20, {"scotch_single_malt", "scotch_blend"}),
    ("DST_003", "Munster", "IE", 51.95, -8.30, {"irish", "liqueur"}),
    ("DST_004", "Kentucky", "US", 37.80, -85.40, {"bourbon"}),
    ("DST_005", "Jalisco Valley", "MX", 20.88, -103.80, {"tequila"}),
    ("DST_006", "Jalisco Highlands", "MX", 20.70, -102.30, {"tequila"}),
    ("DST_007", "Wielkopolska", "PL", 52.40, 16.90, {"vodka", "gin"}),
    ("DST_008", "Skane", "SE", 55.90, 14.30, {"vodka"}),
    ("DST_009", "Thames", "GB", 51.50, -0.10, {"gin"}),
    ("DST_010", "Loire", "FR", 47.47, -0.50, {"liqueur"}),
    ("DST_011", "Piemonte", "IT", 45.07, 7.70, {"liqueur"}),
    ("DST_012", "Karnataka", "IN", 12.95, 77.60, {"indian_whisky"}),
    ("DST_013", "Grande Champagne", "FR", 45.60, -0.30, {"cognac"}),
]

# Geographic zones narrower than a country, used by rules of origin
ZONES = {"Stirling": "Scotland", "Perth": "Scotland", "Dundee": "Scotland", "Inverness": "Scotland",
         "Speyside": "Scotland", "Islay": "Scotland", "Angouleme": "Cognac", "Grande Champagne": "Cognac"}

# Minimum regional volume for a product to have its own bottling source in the fictional baseline
REGIONAL_SOURCE_MIN = 3e6

# Complexity coefficient = quality factor × maturation factor (Premium highest, then Flavours; aged > clear)
QUALITY_FACTOR = {"Original": 1.0, "Flavours": 1.15, "Premium": 1.30}
LIQUID_FACTOR = {"clear": 1.0, "aged": 1.10}

# (code, city, iso2, lat, lon)
DCS = [
    ("DC_001", "Paris", "FR", 48.86, 2.35), ("DC_002", "Rotterdam", "NL", 51.92, 4.48),
    ("DC_003", "Madrid", "ES", 40.42, -3.70), ("DC_004", "Milan", "IT", 45.46, 9.19),
    ("DC_005", "Warsaw", "PL", 52.23, 21.01), ("DC_006", "Stockholm", "SE", 59.33, 18.07),
    ("DC_007", "Istanbul", "TR", 41.01, 28.98), ("DC_008", "Dubai", "AE", 25.20, 55.27),
    ("DC_009", "Lagos", "NG", 6.52, 3.38), ("DC_010", "Johannesburg", "ZA", -26.20, 28.05),
    ("DC_011", "Nairobi", "KE", -1.29, 36.82), ("DC_012", "Newark", "US", 40.74, -74.17),
    ("DC_013", "Los Angeles", "US", 34.05, -118.24), ("DC_014", "Mexico City", "MX", 19.43, -99.13),
    ("DC_015", "Sao Paulo", "BR", -23.55, -46.63), ("DC_016", "Mumbai", "IN", 19.08, 72.88),
    ("DC_017", "Singapore", "SG", 1.35, 103.82), ("DC_018", "Shanghai", "CN", 31.23, 121.47),
    ("DC_019", "Sydney", "AU", -33.87, 151.21), ("DC_020", "Tokyo", "JP", 35.68, 139.69),
]

LABOR_INDEX = {"GB": 0.95, "IE": 0.95, "FR": 1.0, "NL": 1.0, "DE": 1.05, "IT": 0.85, "ES": 0.75,
               "PL": 0.45, "SE": 1.10, "FI": 1.05, "US": 1.0, "CA": 0.95, "MX": 0.30, "BR": 0.35,
               "IN": 0.18, "AU": 1.05, "ZA": 0.30, "KE": 0.15, "NG": 0.15}

# Relative spirits market weight by country (fictional index)
MARKET_WEIGHT = {"US": 30, "IN": 18, "GB": 8, "MX": 7, "BR": 6, "FR": 6, "DE": 5, "CN": 6, "JP": 4,
                 "PL": 4, "ES": 4, "IT": 3, "ZA": 3, "NG": 3, "KE": 2, "AU": 3, "CA": 3, "PH": 3,
                 "TH": 3, "KR": 3, "TR": 2, "AE": 2, "NL": 2, "BE": 2, "SE": 1.5, "IE": 1.5}

# "Natural" home region of each sub-category (brands sell more there)
SUBTYPE_HOME = {"scotch_single_malt": "Europe West", "scotch_blend": "Europe West", "irish": "Europe West",
                "bourbon": "North America", "indian_whisky": "Asia South", "tequila": "Latin America",
                "vodka": "Europe East", "gin": "Europe West", "liqueur": "Europe South", "cognac": "North America"}


@dataclass
class Truth:
    sites: pd.DataFrame
    lines: pd.DataFrame
    products: pd.DataFrame
    markets: pd.DataFrame
    demand: pd.DataFrame
    baseline_allocation: pd.DataFrame
    dry_goods_cost: pd.DataFrame
    transport_rates: pd.DataFrame
    transport_lanes: pd.DataFrame
    capex_catalog: pd.DataFrame
    copackers: pd.DataFrame
    parameters: pd.DataFrame
    line_baseline: pd.DataFrame = field(default=None)  # line-level detail (not shared by the client)

    def tables(self) -> dict[str, pd.DataFrame]:
        return {k: v for k, v in self.__dict__.items() if isinstance(v, pd.DataFrame) and k != "line_baseline"}


def _brand_names(rng: np.random.Generator, n: int) -> list[str]:
    """Invented brand names built from syllables (no real brand intended)."""
    starts = ["Var", "Kel", "Bran", "Tor", "Ost", "Mir", "Dal", "Fen", "Kor", "Lum", "Zar", "Quel", "Hav", "Sol",
              "Ner", "Vel", "Ash", "Cal", "Tav", "Run", "Ebr", "Orv", "Pel", "Syl", "Grav", "Nol", "Ird", "Yen"]
    mids = ["a", "e", "i", "o", "u", "ae", "io", "ar", "en", "il", "or"]
    ends = ["nok", "vora", "mere", "dris", "vane", "thal", "lisk", "rova", "ment", "cair", "brin", "taro",
            "lune", "vesk", "dane", "sora", "quin", "vell", "mora", "tash"]
    names: set[str] = set()
    while len(names) < n:
        names.add(rng.choice(starts) + rng.choice(mids) + rng.choice(ends))
    return sorted(names)


def build_truth(seed: int = 42) -> Truth:
    rng = np.random.default_rng(seed)
    cty = COUNTRIES.set_index("iso2")

    # ---------------------------- Sites ----------------------------------- #
    site_rows = []
    for i, (city, iso, lat, lon, n_lines, _aged_share) in enumerate(BOTTLING, start=1):
        labor = LABOR_INDEX[iso]
        site_rows.append(dict(
            site_id=f"BTL_{i:03d}", name=f"Arventis {city}", city=city, country=iso,
            region=cty.loc[iso, "region"], zone=ZONES.get(city), lat=lat, lon=lon, site_type="bottling", is_active=True,
            fixed_cost_eur=round(float(rng.uniform(1.5e6, 4.0e6) * n_lines * (0.5 + 0.5 * labor)), -3),
            closure_cost_eur=None, labor_cost_index=labor))
    for code, city, iso, lat, lon, _ in DISTILLERIES:
        site_rows.append(dict(site_id=code, name=f"Arventis {city} Distillery", city=city, country=iso,
                              region=cty.loc[iso, "region"], zone=ZONES.get(city), lat=lat, lon=lon, site_type="distillery",
                              is_active=True, fixed_cost_eur=None, closure_cost_eur=None,
                              labor_cost_index=LABOR_INDEX.get(iso)))
    for code, city, iso, lat, lon in DCS:
        site_rows.append(dict(site_id=code, name=f"Arventis DC {city}", city=city, country=iso,
                              region=cty.loc[iso, "region"], zone=None, lat=lat, lon=lon, site_type="dc",
                              is_active=True, fixed_cost_eur=None, closure_cost_eur=None, labor_cost_index=None))
    sites = pd.DataFrame(site_rows)
    # DC running and closure costs (own generator, so the rest of the fictional data does not move)
    rng_dc = np.random.default_rng(seed + 7)
    is_dc = sites.site_type == "dc"
    sites.loc[is_dc, "fixed_cost_eur"] = (rng_dc.uniform(1.5e6, 4.5e6, int(is_dc.sum()))
                                          * sites.loc[is_dc, "country"].map(LABOR_INDEX).fillna(0.8).clip(0.4, 1.2)).round(-3)
    sites.loc[is_dc, "closure_cost_eur"] = (sites.loc[is_dc, "fixed_cost_eur"] * rng_dc.uniform(0.8, 1.6, int(is_dc.sum()))).round(-3)
    btl = sites[sites.site_type == "bottling"].copy()
    sites.loc[btl.index, "closure_cost_eur"] = (btl.fixed_cost_eur * rng.uniform(1.5, 3.0, len(btl))).round(-3)

    # ---------------------------- Lines ----------------------------------- #
    line_rows = []
    for (_city, iso, _lat, _lon, n_lines, aged_share), site_id in zip(BOTTLING, btl.site_id):
        n_aged = int(round(n_lines * aged_share))
        for j in range(n_lines):
            liquid = "aged" if j < n_aged else "clear"
            labor = LABOR_INDEX[iso]
            line_rows.append(dict(
                line_id=f"{site_id}_L{j + 1}", site_id=site_id, liquid_type=liquid,
                capacity_bottles=None,  # set after the baseline allocation
                fixed_cost_eur=round(float(rng.uniform(0.4e6, 1.5e6)), -3),
                variable_conversion_cost_eur_per_bottle=round(float(rng.uniform(0.10, 0.25) * (0.4 + 0.6 * labor)), 4),
                is_active=True))
    lines = pd.DataFrame(line_rows)

    # ---------------------------- Products -------------------------------- #
    n_brands = 212
    brands = _brand_names(rng, n_brands)
    cat_of_brand = rng.choice(CATEGORIES, n_brands, p=[0.31, 0.19, 0.15, 0.12, 0.18, 0.05])
    prod_rows, k = [], 0
    for brand, cat in zip(brands, cat_of_brand):
        if cat == "Whisky":
            subtype = rng.choice(["scotch_single_malt", "scotch_blend", "irish", "bourbon", "indian_whisky"],
                                 p=[0.22, 0.30, 0.12, 0.18, 0.18])
        elif cat in ("Tequila", "Cognac"):
            subtype = cat.lower()
        else:
            subtype = cat.lower()
        tags = []
        if subtype == "scotch_single_malt":
            tags.append("single_malt_scotch")
        if subtype == "irish":
            tags.append("irish_whiskey")
        if subtype == "tequila" and rng.random() < 0.6:
            tags.append("agave_100")
        if subtype == "cognac":
            tags.append("cognac")
        p_premium = {"Whisky": 0.6, "Vodka": 0.4, "Gin": 0.45, "Tequila": 0.55, "Liqueur": 0.25, "Cognac": 0.7}[cat]
        p_flav = {"Whisky": 0.15, "Vodka": 0.6, "Gin": 0.4, "Tequila": 0.2, "Liqueur": 0.35, "Cognac": 0.05}[cat]
        quals = ["Original"] + (["Premium"] if rng.random() < p_premium else []) + \
                (["Flavours"] if rng.random() < p_flav else [])
        liqueur_aged = rng.random() < 0.4
        distils = [d for d in DISTILLERIES if subtype in d[5] or (subtype in ("scotch_single_malt", "scotch_blend")
                                                                  and "scotch_blend" in d[5])]
        dist = distils[rng.integers(len(distils))]
        for q in quals:
            k += 1
            if cat in ("Whisky", "Cognac"):
                liquid = "aged"
            elif cat in ("Vodka", "Gin"):
                liquid = "clear"
            elif cat == "Tequila":
                liquid = "aged" if q == "Premium" else "clear"
            else:
                liquid = "aged" if liqueur_aged else "clear"
            prod_rows.append(dict(
                product_id=f"PRD_{k:04d}", brand=brand, quality=q, category=cat, subtype=subtype,
                liquid_type=liquid, distillery_id=dist[0],
                liters_per_bottle=round(float(rng.uniform(0.70, 0.90)), 2),
                complexity_coef=round(QUALITY_FACTOR[q] * LIQUID_FACTOR[liquid], 3),
                origin_tag=";".join(tags)))
    products = pd.DataFrame(prod_rows)

    # ---------------------------- Markets --------------------------------- #
    dcs = pd.DataFrame(DCS, columns=["dc_id", "city", "iso2", "lat", "lon"])
    m = COUNTRIES.copy()
    d = haversine_km(m.lat.values[:, None], m.lon.values[:, None], dcs.lat.values[None, :], dcs.lon.values[None, :])
    m["dc_id"] = dcs.dc_id.values[d.argmin(axis=1)]
    markets = pd.DataFrame(dict(market_id="MKT_" + m.iso2, country=m.iso2, region=m.region, dc_id=m.dc_id))
    weights = m.iso2.map(MARKET_WEIGHT).fillna(pd.Series(rng.lognormal(-0.6, 0.8, len(m)), index=m.index))

    # ---------------------------- Demand ---------------------------------- #
    total_bottles = 900e6
    raw_size = rng.lognormal(0.0, 1.1, n_brands)
    raw_size = np.minimum(raw_size, 10 * np.median(raw_size))  # no unrealistic mega-brand
    brand_size = pd.Series(raw_size / raw_size.sum() * total_bottles, index=brands)
    q_share = {"Original": 1.0, "Premium": 0.35, "Flavours": 0.25}
    dem_rows = []
    for brand, grp in products.groupby("brand"):
        shares = np.array([q_share[q] for q in grp.quality])
        shares = shares / shares.sum()
        size = brand_size[brand]
        home = SUBTYPE_HOME[grp.subtype.iloc[0]]
        n_mk = int(np.clip(10 + size / 0.4e6, 10, 125))
        w = weights.values * np.where(m.region.values == home, 4.0, 1.0)
        w = w / w.sum()
        chosen = rng.choice(len(m), size=n_mk, replace=False, p=w)
        mw = w[chosen] * rng.uniform(0.5, 1.5, n_mk)
        mw = mw / mw.sum()
        for pid, sh in zip(grp.product_id, shares):
            for idx, wk in zip(chosen, mw):
                bottles = int(round(size * sh * wk, -2))
                if bottles >= 500:
                    dem_rows.append(dict(product_id=pid, market_id="MKT_" + m.iso2.iloc[idx], bottles=bottles))
    demand = pd.DataFrame(dem_rows)

    # ------------------- Baseline allocation (history) -------------------- #
    site_xy = btl.set_index("site_id")[["lat", "lon", "country", "region"]]
    dist_xy = {c: (lat, lon) for c, _, _, lat, lon, _ in DISTILLERIES}
    prod_vol = demand.groupby("product_id").bottles.sum()
    load = {lid: 0.0 for lid in lines.line_id}
    # target max load per line during allocation (heterogeneous → realistic legacy footprint)
    soft_cap = dict(zip(lines.line_id, rng.uniform(10e6, 28e6, len(lines))))
    # "legacy" footprint: each line has its own attractiveness (acquisitions, history…)
    legacy = dict(zip(lines.line_id, rng.uniform(0.8, 1.25, len(lines))))
    alloc = []
    pidx = products.set_index("product_id")
    # Historical regionalisation: a product is bottled for each sales region with enough volume
    # (≥ REGIONAL_SOURCE_MIN bottles) near that region's DCs; smaller regions are served from its largest source.
    dc_xy = dcs.set_index("dc_id")[["lat", "lon"]]
    dc_region = dcs.set_index("dc_id").iso2.map(COUNTRIES.set_index("iso2").region)
    dem_dc = demand.merge(markets[["market_id", "dc_id"]], on="market_id")
    dem_dc["region"] = dem_dc.dc_id.map(dc_region)
    dem_dc = dem_dc.join(dc_xy, on="dc_id")
    for pid in prod_vol.sort_values(ascending=False).index:
        p = pidx.loc[pid]
        cand0 = lines[lines.liquid_type == p.liquid_type].merge(site_xy, left_on="site_id", right_index=True)
        if "single_malt_scotch" in p.origin_tag:
            cand0 = cand0[cand0.site_id.isin(btl[btl.city.isin(["Stirling", "Perth", "Dundee", "Inverness"])].site_id)]
        if "agave_100" in p.origin_tag:
            cand0 = cand0[cand0.country == "MX"]
        if "cognac" in p.origin_tag:
            cand0 = cand0[cand0.site_id.isin(btl[btl.city == "Angouleme"].site_id)]
        dlat, dlon = dist_xy[p.distillery_id]
        km_dist = haversine_km(dlat, dlon, cand0.lat.values, cand0.lon.values)
        d = dem_dc[dem_dc.product_id == pid]
        reg = (d.assign(wlat=d.lat * d.bottles, wlon=d.lon * d.bottles).groupby("region")
               [["bottles", "wlat", "wlon"]].sum().sort_values("bottles", ascending=False))
        big = reg[reg.bottles >= REGIONAL_SOURCE_MIN]
        if big.empty:
            big = reg.head(1)
        chunks = big.copy()
        chunks.loc[chunks.index[0], "bottles"] += reg.drop(big.index).bottles.sum()  # small regions → main source
        for _, ch in chunks.iterrows():
            mlat, mlon = (reg.loc[ch.name, "wlat"] / reg.loc[ch.name, "bottles"],
                          reg.loc[ch.name, "wlon"] / reg.loc[ch.name, "bottles"])
            km_mkt = haversine_km(mlat, mlon, cand0.lat.values, cand0.lon.values)
            km = 0.5 * km_dist + 0.5 * km_mkt
            # load-aware: an already busy line is less attractive, so the legacy footprint uses every line
            busy = np.array([load[lid] / soft_cap[lid] for lid in cand0.line_id])
            score = (km + 300) * cand0.line_id.map(legacy).values * rng.uniform(0.9, 1.1, len(cand0)) * (0.3 + busy)
            cand = cand0.assign(score=score).sort_values("score")
            vol = float(ch.bottles)
            max_lines = 1 if vol < 5e6 else int(min(4, 1 + vol // 15e6))
            remaining, used = vol, 0
            # fill the best-ranked line up to its target load, then the next one
            for line_id in cand.line_id:
                if remaining <= 0 or used == max_lines:
                    break
                room = soft_cap[line_id] - load[line_id]
                if room < min(remaining, 1e6):
                    continue
                take = remaining if used == max_lines - 1 and room >= remaining else min(remaining, room)
                load[line_id] += take
                alloc.append(dict(product_id=pid, line_id=line_id, bottles=take))
                remaining -= take
                used += 1
            if remaining > 0:  # leftover → least loaded compatible line (relative to its target)
                lid = min(cand.line_id, key=lambda x: load[x] / soft_cap[x])
                load[lid] += remaining
                alloc.append(dict(product_id=pid, line_id=lid, bottles=remaining))
    alloc = pd.DataFrame(alloc)
    alloc["bottles"] = alloc.bottles.round().astype(int)
    # fix rounding so that baseline == demand exactly
    diff = prod_vol - alloc.groupby("product_id").bottles.sum()
    first = alloc.groupby("product_id").head(1).index
    alloc.loc[first, "bottles"] += alloc.loc[first, "product_id"].map(diff).astype(int).values
    load = alloc.groupby("line_id").bottles.sum().reindex(lines.line_id, fill_value=0).to_dict()
    line_baseline = alloc.groupby(["product_id", "line_id"], as_index=False).bottles.sum()

    # Capacities: load / utilisation (deliberate over-capacity → closure levers)
    util = rng.uniform(0.62, 0.90, len(lines))
    loads = lines.line_id.map(load).values
    cap = np.where(loads > 0, np.maximum(loads / util, 2e6), rng.uniform(4e6, 10e6, len(lines)))
    lines["capacity_bottles"] = (np.round(cap / 1e5) * 1e5).astype(int)

    baseline = (line_baseline.merge(lines[["line_id", "site_id"]], on="line_id")
                .groupby(["product_id", "site_id"], as_index=False).bottles.sum())

    # ---------------------------- Costs ----------------------------------- #
    regions = sorted(COUNTRIES.region.unique())
    reg_idx = {r: float(rng.uniform(0.85, 1.2)) for r in regions}
    dg_rows = []
    for r in regions:
        for q, (g, c, cl, lb) in {"Original": (0.35, 0.06, 0.05, 0.03), "Premium": (0.70, 0.12, 0.12, 0.07),
                                  "Flavours": (0.40, 0.07, 0.06, 0.04)}.items():
            f = reg_idx[r]
            dg_rows.append(dict(region=r, quality=q, glass_eur=round(g * f, 3), carton_eur=round(c * f, 3),
                                closure_eur=round(cl * f, 3), label_eur=round(lb * f, 3)))
    dry_goods = pd.DataFrame(dg_rows)

    tr_rows = []
    for r in regions:
        tr_rows.append(dict(region=r, flow_type="bulk", cost_per_km_per_unit=round(float(rng.uniform(0.00007, 0.00013)), 6),
                            unit="EUR/L/km"))
        tr_rows.append(dict(region=r, flow_type="finished", cost_per_km_per_unit=round(float(rng.uniform(0.00005, 0.00010)), 6),
                            unit="EUR/bottle/km"))
    transport_rates = pd.DataFrame(tr_rows)

    # Explicit lanes: long-haul (sea) freight is much cheaper per km than the road rate, so every bottling site
    # → DC pair beyond 3,000 km has a quoted lane cost (as in a forwarder's rate card)
    lane_rows = []
    for _, s in btl.iterrows():
        for _, dcr in dcs.iterrows():
            km = haversine_km(s.lat, s.lon, dcr.lat, dcr.lon) * 1.3
            if km > 3000:
                lane_rows.append(dict(origin_id=s.site_id, dest_id=dcr.dc_id, flow_type="finished",
                                      cost_per_unit=round(float(0.03 + km * 0.000012 * rng.uniform(0.9, 1.1)), 4),
                                      unit="EUR/bottle"))
    transport_lanes = pd.DataFrame(lane_rows)

    capex_catalog = pd.DataFrame([
        dict(capex_type="line_transfer", value_eur=2.5e6, note="Moving a line between sites"),
        dict(capex_type="line_conversion", value_eur=1.2e6, note="Converting a line clear <-> aged"),
        dict(capex_type="greenfield_line", value_eur=15e6, note="New line on a greenfield site"),
        dict(capex_type="copack_setup", value_eur=0.3e6, note="Co-packer set-up per product"),
        dict(capex_type="transfer_cost_per_bottle", value_eur=0.03, note="Requalification, one-off EUR per transferred bottle"),
        dict(capex_type="product_site_qualification", value_eur=100e3,
             note="One-off EUR to bottle a product on a site where it is not bottled today (trials, artwork and "
                  "label registration, change parts, quality release) — assumption to validate"),
    ])
    copackers = pd.DataFrame([
        dict(copacker_id=f"CPK_{i:03d}", region=COUNTRIES.set_index("iso2").loc[iso, "region"], country=iso,
             lat=lat, lon=lon, capacity_bottles=int(rng.uniform(5e6, 20e6) // 1e5 * 1e5),
             cost_per_bottle=round(float(rng.uniform(0.25, 0.55)), 3), allowed_categories=cats)
        for i, (iso, lat, lon, cats) in enumerate([
            ("PL", 50.06, 19.94, "Vodka;Gin"), ("ES", 41.39, 2.17, "Gin;Liqueur;Vodka"),
            ("US", 32.78, -96.80, "Vodka;Gin;Liqueur"), ("MX", 25.69, -100.32, "Liqueur;Vodka"),
            ("ZA", -33.92, 18.42, "Vodka;Gin;Liqueur"), ("IN", 28.61, 77.21, "Whisky;Vodka"),
            ("PH", 14.60, 120.98, "Gin;Vodka"), ("GB", 52.49, -1.89, "Gin;Vodka;Liqueur")], start=1)])
    parameters = pd.DataFrame([
        dict(key="wacc", value=0.08, note="Weighted average cost of capital"),
        dict(key="amortization_years", value=7, note="Annualisation period for capex / one-off costs"),
        dict(key="annualization_method", value="crf", note="linear or crf"),
        dict(key="road_detour_factor", value=1.3, note="Road distance / straight-line distance"),
        dict(key="currency", value="EUR", note=""),
        dict(key="base_year", value=2025, note=""),
    ])

    return Truth(sites=sites, lines=lines, products=products, markets=markets, demand=demand,
                 baseline_allocation=baseline, dry_goods_cost=dry_goods, transport_rates=transport_rates,
                 transport_lanes=transport_lanes, capex_catalog=capex_catalog, copackers=copackers,
                 parameters=parameters, line_baseline=line_baseline)


if __name__ == "__main__":
    t = build_truth()
    for name, df in t.tables().items():
        print(f"{name:22s} {len(df):6d} rows")
    print("Total demand (M btl):", round(t.demand.bottles.sum() / 1e6, 1))
    print("Total capacity (M btl):", round(t.lines.capacity_bottles.sum() / 1e6, 1))
