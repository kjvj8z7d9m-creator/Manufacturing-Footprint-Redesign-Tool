"""Fictional benchmark database (step 10) for the demo: ~40 candidate locations covering the fictional demand.

EVERY value is invented (order of magnitude only) and labelled FICTIONAL in its `source`. Representative cities
are generic large cities, not sites. Seeded and reproducible:

    python -m demo_data_generator.benchmarks            → data/benchmarks/benchmarks.xlsx
    python -m demo_data_generator.benchmarks --out X    → another path (the tests write to a temporary folder)
"""
from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np
import pandas as pd

from backend.location.benchmarks import load_config, write_workbook
from backend.paths import data_dir, data_path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = "FICTIONAL demo benchmark (training data, not a real study)"
YEAR = 2025
COUNTRY_REGION = pd.read_csv(ROOT / "config" / "reference" / "countries.csv", keep_default_na=False) \
    .set_index("iso2").region.to_dict()

# (location suffix, iso2, representative city, lat, lon) — one per country, three for the United States
LOCATIONS = [
    ("", "FR", "Lyon", 45.76, 4.84), ("", "GB", "Manchester", 53.48, -2.24), ("", "IE", "Dublin", 53.35, -6.26),
    ("", "DE", "Frankfurt", 50.11, 8.68), ("", "NL", "Rotterdam", 51.92, 4.48), ("", "BE", "Antwerp", 51.22, 4.40),
    ("", "ES", "Valencia", 39.47, -0.38), ("", "PT", "Porto", 41.15, -8.61), ("", "IT", "Milan", 45.46, 9.19),
    ("", "PL", "Lodz", 51.76, 19.46), ("", "CZ", "Brno", 49.20, 16.61), ("", "HU", "Gyor", 47.69, 17.63),
    ("", "RO", "Cluj-Napoca", 46.77, 23.60), ("", "SE", "Gothenburg", 57.71, 11.97), ("", "FI", "Tampere", 61.50, 23.76),
    ("", "TR", "Izmir", 38.42, 27.14), ("", "AE", "Dubai", 25.20, 55.27), ("", "EG", "Alexandria", 31.20, 29.92),
    ("", "MA", "Tangier", 35.76, -5.83), ("", "NG", "Lagos", 6.52, 3.38), ("", "KE", "Nairobi", -1.29, 36.82),
    ("", "ZA", "Durban", -29.86, 31.02), ("_E", "US", "Charlotte", 35.23, -80.84),
    ("_C", "US", "Dallas", 32.78, -96.80), ("_W", "US", "Reno", 39.53, -119.81), ("", "CA", "Toronto", 43.65, -79.38),
    ("", "MX", "Guadalajara", 20.67, -103.35), ("", "CO", "Bogota", 4.71, -74.07), ("", "EC", "Guayaquil", -2.17, -79.92),
    ("", "BR", "Campinas", -22.91, -47.06), ("", "AR", "Rosario", -32.95, -60.65), ("", "CL", "Santiago", -33.45, -70.67),
    ("", "IN", "Pune", 18.52, 73.86), ("", "CN", "Suzhou", 31.30, 120.59), ("", "JP", "Nagoya", 35.18, 136.91),
    ("", "KR", "Busan", 35.18, 129.08), ("", "TH", "Bangkok", 13.76, 100.50), ("", "VN", "Ho Chi Minh City", 10.82, 106.63),
    ("", "PH", "Manila", 14.60, 120.98), ("", "AU", "Melbourne", -37.81, 144.96),
]

# (currency, fx EUR per unit, operator cost k EUR, electricity EUR/MWh, gas EUR/MWh, land EUR/m², cost index)
COUNTRY = {
    "FR": ("EUR", 1.0, 46, 120, 50, 60, 1.00), "GB": ("GBP", 1.17, 42, 160, 55, 110, 1.02),
    "IE": ("EUR", 1.0, 44, 170, 55, 90, 1.03), "DE": ("EUR", 1.0, 50, 150, 52, 90, 1.05),
    "NL": ("EUR", 1.0, 48, 135, 50, 140, 1.04), "BE": ("EUR", 1.0, 52, 130, 48, 100, 1.04),
    "ES": ("EUR", 1.0, 32, 110, 45, 45, 0.85), "PT": ("EUR", 1.0, 22, 110, 48, 35, 0.75),
    "IT": ("EUR", 1.0, 38, 160, 52, 55, 0.92), "PL": ("PLN", 0.23, 18, 140, 50, 30, 0.62),
    "CZ": ("CZK", 0.04, 20, 150, 52, 35, 0.66), "HU": ("HUF", 0.0025, 16, 140, 50, 25, 0.60),
    "RO": ("RON", 0.20, 13, 130, 48, 20, 0.55), "SE": ("SEK", 0.087, 50, 70, 60, 50, 1.08),
    "FI": ("EUR", 1.0, 45, 75, 60, 40, 1.05), "TR": ("EUR", 1.0, 12, 110, 35, 40, 0.55),
    "AE": ("USD", 0.92, 22, 75, 20, 120, 0.85), "EG": ("USD", 0.92, 5, 55, 15, 25, 0.40),
    "MA": ("EUR", 1.0, 8, 100, 45, 30, 0.50), "NG": ("USD", 0.92, 5, 120, 25, 40, 0.55),
    "KE": ("USD", 0.92, 5, 140, 40, 35, 0.55), "ZA": ("USD", 0.92, 11, 85, 35, 25, 0.55),
    "US": ("USD", 0.92, 50, 75, 22, 45, 1.00), "CA": ("USD", 0.92, 45, 70, 20, 40, 0.98),
    "MX": ("USD", 0.92, 10, 95, 22, 40, 0.55), "CO": ("USD", 0.92, 8, 110, 30, 35, 0.55),
    "EC": ("USD", 0.92, 8, 90, 30, 30, 0.55), "BR": ("BRL", 0.17, 12, 110, 45, 30, 0.65),
    "AR": ("USD", 0.92, 11, 80, 25, 25, 0.65), "CL": ("USD", 0.92, 14, 120, 45, 50, 0.70),
    "IN": ("INR", 0.011, 5, 95, 45, 40, 0.42), "CN": ("USD", 0.92, 13, 85, 45, 60, 0.60),
    "JP": ("USD", 0.92, 40, 180, 60, 200, 1.10), "KR": ("USD", 0.92, 35, 110, 60, 150, 0.95),
    "TH": ("USD", 0.92, 8, 105, 50, 50, 0.50), "VN": ("USD", 0.92, 6, 75, 50, 45, 0.45),
    "PH": ("USD", 0.92, 6, 150, 55, 50, 0.50), "AU": ("USD", 0.92, 52, 130, 45, 70, 1.08),
}

# finished-goods road rate (EUR / bottle / km) by origin region; bulk = 1.3 × finished per litre
REGION_ROAD = {"Europe West": 0.00009, "Europe North": 0.00010, "Europe South": 0.00008, "Europe East": 0.00006,
               "Middle East": 0.00007, "Africa North": 0.00007, "Africa Sub-Saharan": 0.00010,
               "North America": 0.00008, "Latin America": 0.00008, "Asia South": 0.00005, "Asia East": 0.00007,
               "Asia Southeast": 0.00006, "Asia Central": 0.00008, "Oceania": 0.00009}

ARCHETYPES = [
    # archetype, capacity unit, equipment capex / unit, site capex, overhead / yr, FTE op / tech / sup per unit,
    # m² plant / warehouse / land per unit, lead time, module bottles, min / max modules
    ("bottling", 1e6, 0.4e6, 20e6, 4.0e6, 1.2, 0.30, 0.10, 150, 200, 600, 24, 15e6, 1, 12),
    ("distillery", 1e6, 1.5e6, 40e6, 5.0e6, 0.6, 0.30, 0.10, 400, 1000, 3000, 36, 10e6, 1, 8),
    ("dc", 1e6, 0.1e6, 10e6, 2.0e6, 0.4, 0.05, 0.05, 0, 300, 700, 12, 50e6, 1, 6),
]
NORMS = [("bottling", 0.05, 0.03), ("distillery", 0.30, 1.20), ("dc", 0.01, 0.0)]


def build(seed: int = 11) -> dict[str, pd.DataFrame]:
    rng = np.random.default_rng(seed)
    meta = lambda cur="EUR", conf="medium": dict(source=SOURCE, year=YEAR, currency=cur, confidence=conf,
                                                 comment="fictional")
    loc, lab, en, re_ = [], [], [], []
    for suffix, iso, city, lat, lon in LOCATIONS:
        cur, fx = COUNTRY[iso][:2]
        loc.append(dict(location_id=f"LOC_{iso}{suffix}", country=iso, region=COUNTRY_REGION[iso], city=city,
                        lat=lat, lon=lon, fx_to_eur=fx, **meta(cur, "high")))
    for iso, (cur, fx, op, elec, gas, land, idx) in COUNTRY.items():
        n = lambda: float(rng.uniform(0.95, 1.05))
        local = lambda eur, fx=fx: round(eur / fx, 6 if fx > 0.5 else 2)
        conf = "medium" if idx >= 0.6 else "low"
        lab.append(dict(country=iso, location_id=None, operator_cost_per_fte=local(op * 1e3 * n()),
                        technician_cost_per_fte=local(op * 1.25e3 * n()), supervisor_cost_per_fte=local(op * 1.6e3 * n()),
                        annual_hours=float(rng.choice([1600, 1700, 1800, 1900, 2000, 2100])), **meta(cur, conf)))
        en.append(dict(country=iso, electricity_per_mwh=local(elec * n()), gas_per_mwh=local(gas * n()), **meta(cur, conf)))
        re_.append(dict(country=iso, land_per_m2=local(land * n()), plant_construction_per_m2=local(1300 * idx * n()),
                        warehouse_construction_per_m2=local(650 * idx * n()), country_cost_index=idx, **meta(cur, conf)))
    # a location-level labour override (higher wages in the western US hub), to exercise the contract
    lab.append(dict(country="US", location_id="LOC_US_W", operator_cost_per_fte=round(56e3 / 0.92),
                    technician_cost_per_fte=round(70e3 / 0.92), supervisor_cost_per_fte=round(90e3 / 0.92),
                    annual_hours=1900.0, **meta("USD", "medium")))
    arch = [dict(zip(["archetype", "capacity_unit_bottles", "capex_per_capacity_unit", "site_capex",
                      "fixed_overhead_per_year", "operator_fte_per_capacity_unit", "technician_fte_per_capacity_unit",
                      "supervisor_fte_per_capacity_unit", "plant_m2_per_capacity_unit", "warehouse_m2_per_capacity_unit",
                      "land_m2_per_capacity_unit", "lead_time_months", "module_capacity_bottles", "min_modules",
                      "max_modules"], a), **meta()) for a in ARCHETYPES]
    norms = [dict(archetype=a, electricity_kwh_per_bottle=e, gas_kwh_per_bottle=g, **meta()) for a, e, g in NORMS]
    lg = []
    for region, road in REGION_ROAD.items():
        for flow, f in (("finished", 1.0), ("bulk", 1.3)):
            lg.append(dict(region=region, flow_type=flow, road_cost_per_unit_km=round(road * f * float(rng.uniform(0.95, 1.05)), 7),
                           sea_fixed_per_unit=0.03 * f, sea_cost_per_unit_km=round(0.000012 * f, 7),
                           sea_threshold_km=3000.0, detour_factor=1.3, **meta()))
    return dict(locations=pd.DataFrame(loc), labour=pd.DataFrame(lab), energy=pd.DataFrame(en),
                real_estate=pd.DataFrame(re_), site_archetypes=pd.DataFrame(arch), operating_norms=pd.DataFrame(norms),
                logistics=pd.DataFrame(lg))


def generate(out: Path | str | None = None, seed: int = 11) -> Path:
    """Writes the fictional benchmark workbook. Without `out`, it never replaces an existing workbook of a data
    folder that is not a demo folder (it may be the team's own benchmark database)."""
    if not out:
        out = data_path(load_config()["path"])
        if out.exists() and not (data_dir() / ".demo_data").exists():
            raise FileExistsError(f"{out} already exists in a data folder that is not a demo folder: kept as is "
                                  "(pass --out to write the fictional benchmarks elsewhere)")
    return write_workbook(Path(out), build(seed))


def main(argv=None):
    ap = argparse.ArgumentParser(description="Fictional benchmark database (demo)")
    ap.add_argument("--out", default=None)
    ap.add_argument("--seed", type=int, default=11)
    ap.add_argument("--if-missing", action="store_true", help="do nothing when the workbook already exists")
    a = ap.parse_args(argv)
    target = Path(a.out) if a.out else data_path(load_config()["path"])
    if a.if_missing and target.exists():
        print(f"Benchmark workbook kept: {target}")
        return
    try:
        print(f"Fictional benchmarks written: {generate(a.out, a.seed)}")
    except FileExistsError as e:
        raise SystemExit(f"STOP: {e}") from None


if __name__ == "__main__":
    main()
