"""Normalisation of raw values: text, codes, site names, countries, units.

Every function returns `None` when it cannot interpret a value: the caller (the ingestion
engine) then records an issue in `_issues`. Nothing is guessed silently.
"""
from __future__ import annotations

import math
import re
import unicodedata
from functools import lru_cache
from pathlib import Path

import pandas as pd
import yaml

ROOT = Path(__file__).resolve().parents[2]


def is_missing(v) -> bool:
    if v is None:
        return True
    if isinstance(v, float) and math.isnan(v):
        return True
    return isinstance(v, str) and v.strip() == ""


def norm_text(v) -> str:
    """Lower case, no accents, punctuation → space, collapsed spaces."""
    s = unicodedata.normalize("NFKD", str(v)).encode("ascii", "ignore").decode()
    s = re.sub(r"[^a-z0-9]+", " ", s.lower())
    return re.sub(r"\s+", " ", s).strip()


VOCABULARY_PATH = ROOT / "config" / "reference" / "vocabulary.yaml"


def load_vocabulary(path: Path | str = VOCABULARY_PATH) -> dict:
    return yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}


@lru_cache
def vocabulary() -> dict:
    return load_vocabulary()


def from_vocab(kind: str, v) -> str | None:
    if is_missing(v):
        return None
    key = norm_text(v)
    for canonical, variants in vocabulary()[kind].items():
        if key == norm_text(canonical) or key in {norm_text(x) for x in variants}:
            return canonical
    return None


# --------------------------------------------------------------------------- #
# Codes and numbers
# --------------------------------------------------------------------------- #
def product_code(v) -> str | None:
    if is_missing(v):
        return None
    m = re.search(r"prd\D*(\d+)", str(v), flags=re.I)
    return f"PRD_{int(m.group(1)):04d}" if m else None


def to_float(v) -> float | None:
    """Accepts 1 234,5 / 1,234.5 / '12 %'; returns None when unreadable."""
    if is_missing(v):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip().replace(" ", "").replace(" ", "").replace("%", "")
    if "," in s and "." in s:
        s = s.replace(",", "") if s.rfind(".") > s.rfind(",") else s.replace(".", "").replace(",", ".")
    else:
        s = s.replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return None


def liters(v) -> float | None:
    """Bottle size: '0,72' | '72cl' | '720 ml' | '0.72 L' → 0.72."""
    if is_missing(v):
        return None
    if isinstance(v, (int, float)):
        x = float(v)
    else:
        s = str(v).lower().replace(",", ".").replace(" ", "")
        m = re.match(r"^([\d.]+)(ml|cl|l)?$", s)
        if not m:
            return None
        x = float(m.group(1))
        unit = m.group(2) or ("ml" if x > 50 else "cl" if x > 5 else "l")
        x = x / {"ml": 1000, "cl": 100, "l": 1}[unit]
    return round(x, 4) if 0.03 <= x <= 5 else None


def line_number(v) -> int | None:
    m = re.search(r"(\d+)", str(v)) if not is_missing(v) else None
    return int(m.group(1)) if m else None


def unit_key(v) -> str:
    return re.sub(r"\s+", "", str(v).lower().replace("€", "eur"))


# --------------------------------------------------------------------------- #
# Master data: sites and countries
# --------------------------------------------------------------------------- #
def load_site_aliases(path: Path) -> dict[str, str]:
    """Reads the site correspondence table (config/site_aliases.csv): client label → site_id."""
    if not path.exists():
        return {}
    df = pd.read_csv(path, dtype=str, keep_default_na=False)
    df = df[(df.label_in_client_file.str.strip() != "") & (df.site_id.str.strip() != "")]
    return dict(zip(df.label_in_client_file.str.strip(), df.site_id.str.strip()))


class SiteResolver:
    """Recognises a free-text site name and returns its identifier (BTL_xxx, DST_xxx, DC_xxx).

    Rule: generic words ("plant", "bottling", "Arventis"…) are removed, then the site's city is
    looked up in what remains, among sites of the expected type. Entries of the correspondence
    table `config/site_aliases.csv` take precedence (e.g. internal code "PTH").
    """

    def __init__(self, sites: pd.DataFrame, aliases: dict[str, str] | None = None):
        self.stop = set(vocabulary()["site_stopwords"])
        self.aliases = {norm_text(k): v for k, v in (aliases or {}).items()}
        self.by_type: dict[str, list[tuple[str, str]]] = {}
        for _, s in sites.iterrows():
            keys = {self._strip(s.get("city")), self._strip(s.get("name"))} - {""}
            for k in keys:
                self.by_type.setdefault(s.site_type, []).append((k, s.site_id))
        self.ids = set(sites.site_id)

    def _strip(self, v) -> str:
        if is_missing(v):
            return ""
        return " ".join(w for w in norm_text(v).split() if w not in self.stop)

    def resolve(self, v, site_type: str | None = None) -> str | None:
        if is_missing(v):
            return None
        raw = str(v).strip()
        if raw in self.ids:
            return raw
        if norm_text(raw) in self.aliases:
            return self.aliases[norm_text(raw)]
        key = self._strip(raw)
        if not key:
            return None
        types = [site_type] if site_type else list(self.by_type)
        hits = {sid for t in types for k, sid in self.by_type.get(t, []) if k == key}
        if not hits:  # the city is contained in the label ("Stirling plant 2")
            hits = {sid for t in types for k, sid in self.by_type.get(t, [])
                    if re.search(rf"\b{re.escape(k)}\b", key)}
        return hits.pop() if len(hits) == 1 else None


class CountryResolver:
    """Country master (ISO2 / ISO3 / English / French name), then the `country_aliases` of the vocabulary
    (label → ISO2, added by a consultant — rule A22, validated 2026-12-22). An alias pointing to an ISO2 code that is not in
    the country master is ignored."""

    def __init__(self, countries: pd.DataFrame, aliases: dict | None = None):
        self.map: dict[str, str] = {}
        for _, c in countries.iterrows():
            for col in ("iso2", "iso3", "name_en", "name_fr"):
                self.map[norm_text(c[col])] = c.iso2
        known = set(countries.iso2)
        for label, iso in (aliases or {}).items():
            key = norm_text(label)
            if key and key not in self.map and str(iso) in known:
                self.map[key] = str(iso)

    def resolve(self, v) -> str | None:
        return None if is_missing(v) else self.map.get(norm_text(v))


@lru_cache
def countries() -> pd.DataFrame:
    return pd.read_csv(ROOT / "config" / "reference" / "countries.csv", keep_default_na=False)
