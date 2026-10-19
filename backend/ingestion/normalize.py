"""Normalisation des valeurs brutes : textes, codes, noms de sites, pays, unités.

Toutes les fonctions renvoient `None` quand elles ne savent pas interpréter une valeur :
c'est l'appelant (le moteur d'ingestion) qui consigne alors un problème dans `_issues`.
Rien n'est deviné silencieusement.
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
    """minuscules, sans accents, ponctuation → espace, espaces compactés."""
    s = unicodedata.normalize("NFKD", str(v)).encode("ascii", "ignore").decode()
    s = re.sub(r"[^a-z0-9]+", " ", s.lower())
    return re.sub(r"\s+", " ", s).strip()


@lru_cache
def vocabulary() -> dict:
    return yaml.safe_load((ROOT / "config" / "reference" / "vocabulary.yaml").read_text(encoding="utf-8"))


def from_vocab(kind: str, v) -> str | None:
    if is_missing(v):
        return None
    key = norm_text(v)
    for canonical, variants in vocabulary()[kind].items():
        if key == norm_text(canonical) or key in {norm_text(x) for x in variants}:
            return canonical
    return None


# --------------------------------------------------------------------------- #
# Codes et nombres
# --------------------------------------------------------------------------- #
def product_code(v) -> str | None:
    if is_missing(v):
        return None
    m = re.search(r"prd\D*(\d+)", str(v), flags=re.I)
    return f"PRD_{int(m.group(1)):04d}" if m else None


def to_float(v) -> float | None:
    """Accepte 1 234,5 / 1,234.5 / '12 %' ; renvoie None si illisible."""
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
    """Contenance : '0,72' | '72cl' | '720 ml' | '0.72 L' → 0.72."""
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
# Référentiels : sites et pays
# --------------------------------------------------------------------------- #
class SiteResolver:
    """Reconnaît un nom de site libre et renvoie son identifiant (BTL_xxx, DST_xxx, DC_xxx).

    Règle : on retire les mots génériques (« usine », « plant », « Arventis »…) puis on cherche la
    ville du site dans ce qui reste, parmi les sites du type attendu. Les alias manuels de
    `config/aliases.yaml` sont prioritaires (ex. code interne « KMK »).
    """

    def __init__(self, sites: pd.DataFrame, aliases: dict[str, str] | None = None):
        stop = set(vocabulary()["site_stopwords"])
        self.stop = stop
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
        if not hits:  # la ville est contenue dans le libellé (« Glasgow plant 2 »)
            hits = {sid for t in types for k, sid in self.by_type.get(t, [])
                    if re.search(rf"\b{re.escape(k)}\b", key)}
        return hits.pop() if len(hits) == 1 else None


class CountryResolver:
    def __init__(self, countries: pd.DataFrame):
        self.map: dict[str, str] = {}
        for _, c in countries.iterrows():
            for col in ("iso2", "iso3", "name_en", "name_fr"):
                self.map[norm_text(c[col])] = c.iso2

    def resolve(self, v) -> str | None:
        return None if is_missing(v) else self.map.get(norm_text(v))


@lru_cache
def countries() -> pd.DataFrame:
    return pd.read_csv(ROOT / "config" / "reference" / "countries.csv", keep_default_na=False)
