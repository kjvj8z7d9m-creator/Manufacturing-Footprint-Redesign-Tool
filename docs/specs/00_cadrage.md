# P0 — Spécification de cadrage

> Outil de redesign d'empreinte industrielle (bottling spiritueux) — version d'entraînement, données 100 % fictives.
> Statut : **à valider**. Toute décision marquée ⚠️ attend une confirmation.

---

## 1. Périmètre V1

| Élément | Choix V1 | Plus tard |
|---|---|---|
| Horizon | Mono-année | Multi-périodes (transferts phasés) |
| Objectif | Min. coût annuel total, capex et one-off annualisés | Contraintes de payback / NPV |
| Décisions | Sites de **bottling** uniquement | Distilleries, DC, hubs logistiques |
| Unité | Bouteilles | — |
| Options activables | Greenfield, co-packing, conversion de ligne clair ↔ vieilli | — |
| Hors V1 | Droits de douane | V2 (prévu dans le modèle de données) |

### Chaîne modélisée

```
Matières premières (locales, pas de transport)
   → Distillerie (fixe)
   → [transport VRAC, €/litre]
   → Site de bottling (DÉCISION, au niveau ligne)
   → [transport PRODUIT FINI, €/bouteille]
   → Centre de distribution (fixe)
   → Marché (affectation marché→DC = donnée d'entrée)
```

### Granularité produit

- **Unité d'optimisation = Brand × Qualité**, Qualité ∈ {Original, Premium, Flavours}.
- ⚠️ La taille de bouteille n'est pas une dimension de l'unité. Les cadences et capacités de ligne sont donc exprimées en **bouteilles « équivalent mix moyen »**. Si certaines lignes ne savent pas faire certains formats, on réintroduira la taille en V2.
- Attributs portés par chaque unité :
  - catégorie (Tequila / Whisky / Vodka / Gin / Liqueur) ;
  - type de liquide (clair / vieilli) ;
  - distillerie d'origine ;
  - litres moyens par bouteille ;
  - coefficient de complexité.
- La donnée est ingérée au niveau le plus fin disponible, puis agrégée. Le niveau d'agrégation est paramétrable.

---

## 2. Modèle de données cible (Excel consolidé)

Chaque table correspond à un onglet de l'Excel consolidé et à un schéma Pydantic/pandera dans le code.
Chaque table porte aussi une colonne `source` ∈ {`client_raw`, `template`, `assumption`, `mixed`} et une colonne `comment` (champs indispensables manquants). L'origine de chaque valeur, champ par champ, est dans l'onglet `_lineage`.

| Table | Clé | Colonnes principales |
|---|---|---|
| `sites` | site_id | name, country, region, lat, lon, site_type (distillery / bottling / dc / greenfield_candidate), is_active, fixed_cost_eur, closure_cost_eur, labor_cost_index |
| `lines` | line_id | site_id, liquid_type (clair / vieilli), capacity_bottles, fixed_cost_eur, base_conversion_cost_eur_per_bottle, is_active |
| `products` | product_id | brand, quality, category, liquid_type, distillery_id, liters_per_bottle, complexity_coef |
| `markets` | market_id | country, region, dc_id |
| `demand` | product_id, market_id | bottles |
| `baseline_allocation` | product_id, site_id | bottles (production actuelle par site → sert à calculer les transferts ; le client ne connaît en général pas le détail par ligne) |
| `dry_goods_cost` | region, quality | glass, carton, closure, label (€/bouteille) |
| `transport_rates` | region, flow_type (bulk / finished) | cost_per_km_per_unit (€/L/km ou €/bouteille/km) |
| `transport_lanes` | origin_id, dest_id, flow_type | cost_per_unit — **prioritaire sur le calcul au km** |
| `capex_catalog` | capex_type | value_eur, note — types : line_transfer, line_conversion, greenfield_line, copack_setup, transfer_cost_per_bottle |
| `copackers` | copacker_id | region, lat, lon, capacity_bottles, cost_per_bottle, allowed_categories |
| `parameters` | key | value, note — clés : wacc, amortization_years, annualization_method (linear / crf), road_detour_factor |

### Règles d'ingestion : template + données client

On reçoit en général un **template à moitié rempli** et des **fichiers client bruts**.

- **Priorité par défaut** : `client_raw` > `template` > `assumption`. Cette priorité est paramétrable par table.
- Chaque fichier source est décrit dans `config/mapping.yaml` :
  - fichier → onglet ;
  - colonne source → champ cible ;
  - unité ;
  - transformations.
- Quand deux sources se contredisent, l'écart est **remonté dans le rapport qualité**. Le conflit n'est jamais tranché en silence.
- Les distances sont calculées par haversine × facteur de détour, sauf si une lane existe.
- **Référentiel des sites** : il vient de l'onglet `sites` du template (identifiants BTL_xxx / DST_xxx / DC_xxx). Les libellés libres des fichiers client (« Usine de Glasgow », « ARVENTIS - GLASGOW »…) y sont rattachés automatiquement ; les cas non reconnus vont dans `config/aliases.yaml`.
- **Unités** : volumes en bouteilles, caisses 9 L ou hl → convertis en bouteilles avec la contenance moyenne du produit (`config/reference/vocabulary.yaml`). Si la contenance est inconnue, repli à 0,75 L, signalé dans `_issues`.
- **Onglets de contrôle** de l'Excel consolidé : `_conflicts`, `_issues`, `_sources`, `_lineage`.

---

## 3. Contrôles qualité (P2)

| Famille | Exemples |
|---|---|
| Complétude | Produit sans demande, ligne sans capacité, site sans coordonnées |
| Cohérence | Somme baseline ≠ somme demande (écart > x %), unités mélangées (L vs bouteilles), produit vieilli sur ligne clair |
| Référentiel | product_id de la demande absent de `products`, market sans DC |
| Valeurs | Coût négatif ou nul, valeur hors bornes (z-score par catégorie), doublons |
| Couverture | % de valeurs `imputed` / `assumption` par table |

| Sources | Contradictions template ↔ client (`_conflicts`), anomalies d'ingestion (`_issues`) |

**Sortie** : un score par table (part des lignes sans anomalie bloquante ni alerte), la part des valeurs venant du client / du template / d'hypothèses, une liste d'anomalies (sévérité *bloquant / alerte / info*) avec l'action suggérée. Onglets `QA_synthese` et `QA_anomalies` dans l'Excel + `qa_report.json` pour le dashboard. Seuils et sévérités dans `config/quality.yaml`.

**Garde-fou** : sur des données propres, aucun contrôle ne doit bloquer (testé).
**Règle** : aucune optimisation n'est possible tant qu'il reste une anomalie *bloquante*.

---

## 4. Formulation mathématique (P4)

### Ensembles

| Symbole | Signification |
|---|---|
| P | produits (Brand × Qualité) |
| S | sites de bottling (existants + candidats greenfield) |
| L | lignes ; L_s désigne les lignes du site s |
| K | centres de distribution (DC) |
| C | co-packers (option) |

### Variables

| Variable | Type | Signification |
|---|---|---|
| x[p,l] | ≥ 0 | bouteilles de p embouteillées sur la ligne l |
| y[p,s,k] | ≥ 0 | flux de p du site s vers le DC k |
| o[s] | binaire | le site s est ouvert |
| u[l] | binaire | la ligne l est active |
| t[p,s] | ≥ 0 | volume de p transféré hors du site s |
| v[l] | binaire | la ligne l est convertie clair ↔ vieilli (option) |

### Contraintes

1. **Demande** : Σ_s y[p,s,k] = d[p,k] (demande agrégée au DC).
2. **Conservation** : Σ_k y[p,s,k] = Σ_{l∈L_s} x[p,l].
3. **Capacité** : Σ_p x[p,l] ≤ cap[l] · u[l].
4. **Ligne ⇒ site** : u[l] ≤ o[s(l)].
5. **Clair / vieilli** : x[p,l] = 0 si le type de liquide de p ≠ celui de l. Avec l'option conversion, la contrainte devient x[p,l] ≤ cap[l] · v[l] pour les couples incompatibles.
6. **Compatibilité et règles d'origine** : x[p,l] = 0 si le couple (p, s) est interdit par le registre.
7. **Transferts** : t[p,s] ≥ baseline[p,s] − Σ_{l∈L_s} x[p,l].
8. **Verrous** : contraintes du registre, par exemple o[s] = 1 (site non fermable) ou Σ_{l∈L_s} x[p,l] ≥ min[p,s] (production maintenue).

### Objectif (coût annuel, €)

```
min   Σ_s F[s]·o[s]                                   coûts fixes sites
    + Σ_s A·Cclose[s]·(1 − o[s])                      fermeture (annualisée)
    + Σ_l G[l]·u[l]                                   coûts fixes lignes
    + Σ_{p,l} c[l]·κ[p]·x[p,l]                        conversion (coût site × complexité)
    + Σ_{p,l} dg[region(l), quality(p)]·x[p,l]        dry goods
    + Σ_{p,l} b[dist(p), s(l)]·lpb[p]·x[p,l]          transport vrac
    + Σ_{p,s,k} τ[s,k]·y[p,s,k]                       transport produit fini
    + Σ_{p,s} A·TC[p]·t[p,s]                          transferts (annualisés)
    + Σ_l A·Cconv·v[l]                                conversion de ligne (option)
    + greenfield / co-packing (option)
```

**Annualisation**

- `A = 1/n` en méthode linéaire.
- `A = r(1+r)^n / ((1+r)^n − 1)` en méthode CRF, avec r = WACC et n = durée.

**Indicateurs de sortie**

- Coût total vs baseline (savings) et capex brut.
- Payback simple.
- Utilisation par ligne.
- Sites fermés.
- Volumes transférés.

### Solveur

Pyomo → **HiGHS** (open source). Avec environ 1 000 unités produit × 120 lignes, on est dans la zone de résolution en quelques secondes à quelques minutes.

---

## 5. Registre de contraintes

Les contraintes sont stockées dans un fichier unique, `config/constraints.yaml`, versionné.
Elles s'éditent de trois façons : par le formulaire du dashboard, par le chatbot (sous forme de proposition), ou à la main.
**Le solveur ne lit que les contraintes `status: validated`.**

```yaml
- id: C001
  type: liquid_segregation        # règle structurelle, toujours active
  description: "Produits clairs et vieillis ne partagent pas une ligne"
  status: validated
  source: project_rule

- id: C002
  type: origin_rule
  scope: {category: Whisky, quality: Premium, brand_tag: single_malt_scotch}
  allowed_regions: [Scotland]
  status: proposed
  source: chatbot
  rationale: "Règle d'embouteillage en Écosse — à confirmer juridiquement"

- id: C003
  type: site_lock_open
  scope: {site_id: BTL_012}
  status: validated
  source: user_ui

- id: C004
  type: min_production
  scope: {product_id: VOD_ORIG_014, site_id: BTL_003}
  min_share: 0.5
  status: proposed
  source: user_ui
```

**Types prévus** : `liquid_segregation`, `origin_rule`, `forbid_product_site`, `site_lock_open`, `site_force_close`, `min_production`, `max_production`, `max_capex`, `enable_greenfield`, `enable_copacking`, `enable_line_conversion`.

---

## 6. Hypothèses (page dédiée du dashboard)

Chaque hypothèse est stockée dans `config/assumptions.yaml` avec sa valeur, sa source et sa date.
**Exemples** :

- coefficient de complexité par qualité (Original 1,0 ; Premium 1,3 ; Flavours 1,15) ;
- indice de coût main-d'œuvre par pays ;
- facteur de détour routier ;
- WACC ;
- durée d'amortissement ;
- coût de transfert par bouteille.

---

## 7. Données fictives

- Groupe fictif « Maison Arventis Spirits ». Aucune ressemblance avec un client réel.
- **Volumétrie** :
  - 35 sites de bottling, 12 distilleries, 20 DC ;
  - environ 210 marques × 3 qualités, soit environ 450 produits actifs (toutes les combinaisons n'existent pas) ;
  - environ 150 pays.
- **Pollution volontaire** :
  - unités mélangées (L / bouteilles / caisses de 6) ;
  - noms de sites orthographiés différemment selon les fichiers ;
  - environ 8 % de valeurs manquantes ;
  - doublons ;
  - P&L site partiel ;
  - template à moitié rempli qui contredit les fichiers bruts sur certains sites.

---

## 8. Architecture et phases

```
footprint-optimizer/
├── CLAUDE.md                 # règles pour Claude / Copilot
├── backend/
│   ├── ingestion/            # P1  mapping.yaml → Excel consolidé
│   ├── quality/              # P2  contrôles + rapport QA
│   ├── model/                # P3  registre contraintes, hypothèses, coûts
│   ├── optimization/         # P4  Pyomo + HiGHS
│   ├── api/                  # P5  FastAPI
│   └── chatbot/              # P6  LLM optionnel → propositions de contraintes
├── frontend/                 # P5  React + Vite + TypeScript
├── config/                   # mapping, constraints, assumptions, parameters
├── data/
│   ├── raw/                  # fichiers fictifs « sales »
│   ├── templates/            # templates de collecte
│   └── consolidated/         # Excel consolidé
├── demo_data_generator/      # P1
├── tests/
└── docs/specs/
```

| Phase | Livrable | Critère d'acceptation |
|---|---|---|
| P0 | Cette spec, structure du repo, CLAUDE.md | Validée par Andoni |
| P1 | Générateur de données fictives + ingestion | Excel consolidé produit en une commande, chaque valeur tracée par sa source |
| P2 | Contrôles qualité | Toutes les pollutions volontaires détectées |
| P3 | Registre de contraintes + hypothèses + modèle de coûts | Coût baseline recalculé et cohérent |
| P4 | Optimisation | Run < 5 min, solution réalisable, savings expliqués par levier |
| P5 | API + dashboard (pages Données, Qualité, Hypothèses, Contraintes, Résultats / carte) | Run lancé depuis l'UI |
| P6 | Chatbot (optionnel, désactivable) | Propose des contraintes, n'applique rien sans validation |
| P7 | Extension DC / hubs, droits de douane, multi-périodes | — |
