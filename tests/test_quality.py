"""Tests P2 : chaque défaut injecté qui n'a pas pu être corrigé par l'ingestion doit être détecté.

Règle : soit l'ingestion a récupéré la bonne valeur (autre source), soit le contrôle qualité
remonte une anomalie sur la même table et la même clé. Aucun défaut ne doit passer en silence.
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import pandas as pd

from backend.ingestion.engine import run
from backend.ingestion.export import write_consolidated
from backend.model.io import load_consolidated
from backend.quality.report import run_quality, write_report
from demo_data_generator.messy import generate

ROOT = Path(__file__).resolve().parents[1]


@lru_cache
def ctx():
    manifest = generate()
    path = ROOT / "data" / "consolidated" / "consolidated.xlsx"
    write_consolidated(run(), path)
    data = load_consolidated(path)
    rep = run_quality(data)
    write_report(rep, path, path.with_name("qa_report.json"))
    return data, rep, manifest


def _flagged(rep, table: str | None = None) -> set[str]:
    f = rep.findings
    f = f[f.severity.isin(["bloquant", "alerte"])]
    if table:
        f = f[f.table == table]
    return set(f.key.astype(str)) | set(f.value.astype(str))


def _missing(data, table, key_cols, field) -> set[str]:
    df = data[table]
    return set(df[df[field].isna()][key_cols].astype(str).agg("|".join, axis=1))


def test_statut_bloquant_tant_que_des_donnees_manquent():
    _, rep, _ = ctx()
    assert rep.status == "bloquant"
    assert rep.is_blocking


def test_volumes_manquants_detectes():
    data, rep, man = ctx()
    flagged = _flagged(rep)
    for pid, mkt in man["sales"]["missing_volume"]:
        assert f"{pid}|{mkt}" in flagged or pid in flagged, (pid, mkt)
    for pid, sid in man["volumes"]["missing_volume"]:
        assert f"{pid}|{sid}" in flagged or pid in flagged, (pid, sid)


def test_produits_absents_du_referentiel_detectes():
    _, rep, man = ctx()
    r01 = set(rep.findings[rep.findings.check_id == "R01"].key)
    assert set(man["referential"]["absent_products"]) <= r01


def test_attributs_produits_manquants_detectes():
    data, rep, man = ctx()
    flagged = _flagged(rep, "products")
    # liquid_type : ceux que l'hypothèse « par catégorie » n'a pas pu compléter
    still_missing = _missing(data, "products", ["product_id"], "liquid_type")
    assert still_missing and still_missing <= flagged
    # contenance : toutes les contenances vides sont signalées
    assert set(man["referential"]["blank_liters_per_bottle"]) <= flagged


def test_sites_sans_cout_fixe_detectes():
    data, rep, man = ctx()
    c03 = set(rep.findings[rep.findings.check_id == "C03"].key)
    s = data["sites"]
    assert set(s[(s.site_type == "bottling") & s.fixed_cost_eur.isna()].site_id) == c03
    assert "KMK" in _flagged(rep)


def test_lignes_incompletes_detectees():
    data, rep, man = ctx()
    flagged = _flagged(rep, "lines")
    for f in ("liquid_type", "base_conversion_cost_eur_per_bottle"):
        assert _missing(data, "lines", ["line_id"], f) <= flagged
    assert set(man["template"]["lines_missing_conversion_cost"]) <= flagged


def test_couts_manquants_par_region_detectes():
    data, rep, man = ctx()
    flagged = _flagged(rep)
    have = set(data["transport_rates"][["region", "flow_type"]].astype(str).agg("|".join, axis=1))
    for reg in man["logistics"]["missing_rate_regions"]:
        for flow in ("bulk", "finished"):
            key = f"{reg}|{flow}"
            used = reg in set(data["sites"][data["sites"].site_type.isin(["bottling", "dc"])].region)
            if used and key not in have:
                assert key in flagged, key


def test_conflits_remontes():
    data, rep, _ = ctx()
    s01 = rep.findings[rep.findings.check_id == "S01"]
    assert len(s01) == len(data.controls["_conflicts"]) > 0


def test_pays_inconnu_remonte():
    _, rep, man = ctx()
    assert set(man["sales"]["unknown_countries"]) <= _flagged(rep)


def test_onglets_qa_ecrits():
    path = ROOT / "data" / "consolidated" / "consolidated.xlsx"
    ctx()
    sheets = pd.ExcelFile(path).sheet_names
    assert "QA_synthese" in sheets and "QA_anomalies" in sheets
    assert (ROOT / "data" / "consolidated" / "qa_report.json").exists()


def test_donnees_propres_sans_anomalie_bloquante():
    """Garde-fou contre les faux positifs : sur la vérité (données propres), aucun contrôle ne bloque."""
    from backend.model.io import Consolidated
    from backend.model.schemas import TABLES
    tables = {}
    for name, spec in TABLES.items():
        df = pd.read_csv(ROOT / "data" / "truth" / f"{name}.csv", keep_default_na=False, na_values=[""])
        for f in spec.fields:
            if f not in df:
                df[f] = pd.NA
        df["source"] = "client_raw"
        df["comment"] = ""
        tables[name] = df
    rep = run_quality(Consolidated(tables, {}))
    assert (rep.findings.severity != "bloquant").all(), rep.findings[rep.findings.severity == "bloquant"].head()
