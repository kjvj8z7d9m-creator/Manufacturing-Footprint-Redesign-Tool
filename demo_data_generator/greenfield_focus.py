"""Fictional demo study for the Greenfield focus region option: 5 candidate cities in one region, criteria values.

EVERY value is invented (order of magnitude only) and labelled FICTIONAL in its `source`. Cities are generic large
cities, not sites. A few values are left missing on purpose, so the page shows coverage and items to collect.
Seeded and reproducible:

    python -m demo_data_generator.greenfield_focus            → <data folder>/greenfield_focus/demo-europe-east/
    python -m demo_data_generator.greenfield_focus --out X    → another studies folder (the tests use a temp folder)
"""
from __future__ import annotations

import argparse
import hashlib
import shutil
from pathlib import Path

import numpy as np

from backend.location import greenfield_focus as gf
from backend.location.focus_scoring import Criterion

SOURCE = "FICTIONAL demo value (training data, not a real study)"
STUDY_ID = "demo-europe-east"
REGION = "Europe East"
# (name, iso2, lat, lon) — generic cities of the fictional region
CANDIDATES = [("Lodz", "PL", 51.76, 19.46), ("Wroclaw", "PL", 51.11, 17.03), ("Brno", "CZ", 49.20, 16.61),
              ("Gyor", "HU", 47.69, 17.63), ("Cluj-Napoca", "RO", 46.77, 23.60)]
# plausible (low, high) of each default criterion — invented
RANGES = {
    "skilled_operators": (8, 40), "technician_availability": (1.5, 8), "labour_market_tension": (8, 25),
    "social_climate": (2, 5), "port_distance": (250, 700), "motorway_distance": (2, 30), "rail_distance": (3, 60),
    "lead_time_markets": (10, 30), "glass_supplier_distance": (40, 350), "power_reliability": (40, 300),
    "renewable_share": (15, 55), "water_stress": (0.5, 3.5), "industrial_water": (200, 1500),
    "natural_hazards": (1, 6), "country_risk": (15, 45), "incentives": (0, 25), "permitting_lead_time": (8, 24),
    "land_availability": (2, 20),
}
# (candidate index, criterion id) left missing on purpose
MISSING = {(1, "industrial_water"), (3, "technician_availability"), (4, "permitting_lead_time")}


def demo_value(name: str, crit: Criterion) -> float:
    """Deterministic fictional value from the candidate name and the criterion id."""
    lo, hi = RANGES.get(crit.id, (0.0, 10.0))
    seed = int(hashlib.sha256(f"{name}|{crit.id}".encode()).hexdigest()[:8], 16)
    x = lo + (hi - lo) * float(np.random.default_rng(seed).random())
    if crit.scoring == "thresholds" and crit.id == "social_climate":
        return float(round(x))
    return float(round(x, 1 if hi - lo < 50 else 0))


def generate(out_root: Path | str | None = None, cfg: dict | None = None) -> Path:
    cfg = cfg or gf.load_config()
    root = Path(out_root) if out_root else gf.studies_dir(cfg)
    if (root / STUDY_ID).exists():
        shutil.rmtree(root / STUDY_ID)      # only the demo study itself is regenerated
    store = gf.StudyStore(root, cfg)
    s = store.create("Demo — Europe East focus", REGION,
                     [dict(name=n, country=c, region=REGION, lat=la, lon=lo, origin="manual") for n, c, la, lo in CANDIDATES],
                     study_id=STUDY_ID)
    entries = [dict(candidate_id=c["candidate_id"], criterion_id=cr.id, value=demo_value(c["name"], cr), source=SOURCE)
               for i, c in enumerate(s["candidates"]) for cr in store.crits if (i, cr.id) not in MISSING]
    store.set_values(STUDY_ID, entries, SOURCE)
    return root / STUDY_ID


def main(argv=None):
    ap = argparse.ArgumentParser(description="Fictional Greenfield focus demo study")
    ap.add_argument("--out", default=None, help="studies folder (default: config/greenfield_focus.yaml output_dir)")
    a = ap.parse_args(argv)
    print(f"Demo greenfield focus study written: {generate(a.out)}")


if __name__ == "__main__":
    main()
