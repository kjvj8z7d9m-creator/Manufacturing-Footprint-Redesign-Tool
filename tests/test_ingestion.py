"""Tests P1 : l'ingestion doit retrouver la vérité à partir des fichiers « sales ».

Les données sont régénérées (déterministes) puis ingérées une fois pour tous les tests.
Chaque défaut injecté par le générateur (data/truth/_pollution_manifest.json) doit être
soit corrigé, soit signalé — jamais absorbé en silence.
"""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

import pandas as pd

from backend.ingestion.engine import run
from backend.model.schemas import TABLES
from demo_data_generator.messy import generate

ROOT = Path(__file__).resolve().parents[1]
TOL = 0.005


@lru_cache
def ctx():
    manifest = generate()
    res = run()
    truth = {n: pd.read_csv(ROOT / "data" / "truth" / f"{n}.csv", keep_default_na=False, na_values=[""])
             for n in TABLES}
    return res, truth, manifest


def _keys(rows):
    return {tuple(r) for r in rows}


def _unreliable_lpb(manifest):
    """Produits dont la contenance est inconnue : leurs conversions caisses/hl utilisent le repli."""
    ref = manifest["referential"]
    return set(ref["absent_products"]) | set(ref["blank_liters_per_bottle"])


# --------------------------------------------------------------------------- #
def test_toutes_les_tables_presentes_et_cles_uniques():
    res, _, _ = ctx()
    for name, spec in TABLES.items():
        df = res.tables[name]
        assert len(df) > 0, name
        assert not df.duplicated(list(spec.key)).any(), f"clés dupliquées dans {name}"
        assert {"source", "comment"} <= set(df.columns)


def test_seul_l_alias_volontaire_reste_non_resolu():
    res, _, man = ctx()
    unresolved = set(res.issues[res.issues.kind == "site_non_resolu"].value)
    assert unresolved == set(man["pnl"]["unresolvable_alias"])


def test_pays_resolus_y_compris_namibie():
    res, truth, man = ctx()
    assert set(res.issues[res.issues.kind == "pays_non_resolu"].value) == set(man["sales"]["unknown_countries"])
    assert "MKT_NA" in set(res.tables["demand"].market_id)


def test_demande_retrouvee():
    res, truth, man = ctx()
    skip = _keys(man["sales"]["missing_volume"])
    bad_lpb = _unreliable_lpb(man)
    m = truth["demand"].merge(res.tables["demand"], on=["product_id", "market_id"], how="left", suffixes=("_t", "_c"))
    assert m.bottles_c.notna().sum() >= len(m) - len(skip) - 2  # 2 = Kosovo hors périmètre
    ok = m[~m.apply(lambda r: (r.product_id, r.market_id) in skip or r.product_id in bad_lpb, axis=1)]
    rel = (ok.bottles_c - ok.bottles_t).abs() / ok.bottles_t
    assert (rel <= TOL).all(), ok[rel > TOL].head()


def test_volumes_baseline_retrouves():
    res, truth, man = ctx()
    skip = _keys(man["volumes"]["missing_volume"])
    bad_lpb = _unreliable_lpb(man)
    m = truth["baseline_allocation"].merge(res.tables["baseline_allocation"], on=["product_id", "site_id"],
                                           how="left", suffixes=("_t", "_c"))
    assert m.bottles_c.notna().sum() == len(m) - len(skip)
    ok = m[~m.apply(lambda r: (r.product_id, r.site_id) in skip or r.product_id in bad_lpb, axis=1)]
    rel = (ok.bottles_c - ok.bottles_t).abs() / ok.bottles_t
    assert (rel <= TOL).all(), ok[rel > TOL].head()


def test_conversions_par_defaut_signalees():
    res, _, man = ctx()
    flagged = set(res.issues[res.issues.kind == "contenance_par_defaut"].key)
    assert flagged <= _unreliable_lpb(man)
    assert flagged, "les produits sans contenance doivent être signalés"


def test_doublons_et_totaux_supprimes_et_traces():
    res, _, man = ctx()
    k = res.issues.kind.value_counts()
    assert k.get("doublon_exact_supprime", 0) == len(man["volumes"]["exact_duplicates"])
    assert k.get("ligne_total_supprimee", 0) == man["volumes"]["total_rows"] + man["sales"]["subtotal_rows"]


def test_pnl_keur_et_signe_negatif():
    res, truth, man = ctx()
    s = res.tables["sites"].set_index("site_id").fixed_cost_eur
    t = truth["sites"].set_index("site_id").fixed_cost_eur
    raw_ids = set(res.lineage[(res.lineage.source_id == "raw_pnl") & (res.lineage.field == "fixed_cost_eur")].key)
    assert len(raw_ids) == 35 - len(man["pnl"]["missing_sites"]) - 1
    for sid in raw_ids:
        assert abs(s[sid] - t[sid]) / t[sid] < 0.001, sid
    assert (res.issues.kind == "valeur_negative_inversee").sum() > 0


def test_conflits_template_detectes():
    res, _, man = ctx()
    found = _keys(res.conflicts[["table", "key", "field"]].values.tolist())
    raw_present = _keys(res.lineage[res.lineage.source_type == "client_raw"][["table", "key", "field"]].values.tolist())
    expected = {tuple(c) for c in man["template"]["conflicts"]}
    detectable = {c for c in expected if c in raw_present}  # le client a aussi fourni la valeur
    assert detectable, "le jeu de test doit contenir des conflits détectables"
    assert detectable <= found


def test_taux_transport_convertis_en_litres():
    res, truth, man = ctx()
    c = res.tables["transport_rates"].set_index(["region", "flow_type"]).cost_per_km_per_unit
    t = truth["transport_rates"].set_index(["region", "flow_type"]).cost_per_km_per_unit
    for key in c.index.intersection(t.index):
        assert abs(c[key] - t[key]) <= 1e-9 + 1e-3 * t[key], key


def test_capacites_lignes():
    res, truth, man = ctx()
    c = res.tables["lines"].set_index("line_id").capacity_bottles
    t = truth["lines"].set_index("line_id").capacity_bottles
    assert set(c.index) == set(t.index)
    rel = ((c - t).abs() / t).dropna()
    assert (rel <= 0.01).all(), rel[rel > 0.01]  # cadence arrondie à la bouteille/h


def test_chaque_valeur_a_une_origine():
    res, _, _ = ctx()
    lin = res.lineage.groupby("table").size()
    for name, spec in TABLES.items():
        df = res.tables[name]
        value_fields = [f for f in spec.fields if f not in spec.key]
        n_values = int(df[value_fields].notna().sum().sum())
        assert lin.get(name, 0) == n_values, name


def test_hypotheses_tracees():
    res, _, _ = ctx()
    p = res.tables["products"]
    assert p.complexity_coef.notna().all()
    lin = res.lineage[(res.lineage.table == "products") & (res.lineage.field == "complexity_coef")]
    assert (lin.source_type == "assumption").all()
    assert (p.source.isin(["mixed", "assumption", "client_raw", "template"])).all()
