# P0 — Scoping specification

> Manufacturing footprint redesign tool (spirits bottling) — training version, 100% fictional data.
> Status: **to be validated**. Any decision marked ⚠️ awaits confirmation.

---

## 1. V1 scope

| Item | V1 choice | Later |
|---|---|---|
| Horizon | Single year | Multi-period (phased transfers) |
| Objective | Minimise total annual cost, with capex and one-off costs annualised | Payback / NPV constraints |
| Decisions | **Bottling** sites only | Distilleries, DCs, logistics hubs |
| Unit | Bottles | — |
| Switchable options | Greenfield, co-packing, line conversion clear ↔ aged | — |
| Out of V1 | Customs duties | V2 (already provided for in the data model) |

### Modelled chain

```
Raw materials (local, no transport)
   → Distillery (fixed)
   → [BULK transport, EUR/litre]
   → Bottling site (DECISION, at line level)
   → [FINISHED GOODS transport, EUR/bottle]
   → Distribution centre (fixed)
   → Market (market → DC assignment = input data)
```

### Product granularity

- **Optimisation unit = Brand × Quality**, Quality ∈ {Original, Premium, Flavours}.
- ⚠️ Bottle size is not a dimension of the unit. Line speeds and capacities are therefore expressed in **"average-mix equivalent" bottles**. If some lines cannot run some formats, bottle size will be reintroduced in V2.
- Attributes of each unit:
  - category (Tequila / Whisky / Vodka / Gin / Liqueur);
  - liquid type (clear / aged);
  - source distillery;
  - average litres per bottle;
  - complexity coefficient.
- Data is ingested at the finest level available, then aggregated. The aggregation level is configurable.

---

## 2. Target data model (consolidated Excel)

Each table is a sheet of the consolidated Excel and a schema in `backend/model/schemas.py`.
Each table also carries a `source` column ∈ {`client_raw`, `template`, `assumption`, `mixed`} and a `comment` column (required fields still missing). The origin of every value, field by field, is in the `_lineage` sheet.

| Table | Key | Main columns |
|---|---|---|
| `sites` | site_id | name, country, region, lat, lon, site_type (distillery / bottling / dc / greenfield_candidate), is_active, fixed_cost_eur, closure_cost_eur, labor_cost_index |
| `lines` | line_id | site_id, liquid_type (clear / aged), capacity_bottles, fixed_cost_eur, base_conversion_cost_eur_per_bottle, is_active |
| `products` | product_id | brand, quality, category, liquid_type, distillery_id, liters_per_bottle, complexity_coef, origin_tag |
| `markets` | market_id | country, region, dc_id |
| `demand` | product_id, market_id | bottles |
| `baseline_allocation` | product_id, site_id | bottles (current production by site → used to compute transfers; clients rarely know the line-level detail) |
| `dry_goods_cost` | region, quality | glass, carton, closure, label (EUR/bottle) |
| `transport_rates` | region, flow_type (bulk / finished) | cost_per_km_per_unit (EUR/L/km or EUR/bottle/km) |
| `transport_lanes` | origin_id, dest_id, flow_type | cost_per_unit — **takes precedence over the per-km calculation** |
| `capex_catalog` | capex_type | value_eur, note — types: line_transfer, line_conversion, greenfield_line, copack_setup, transfer_cost_per_bottle |
| `copackers` | copacker_id | region, lat, lon, capacity_bottles, cost_per_bottle, allowed_categories |
| `parameters` | key | value, note — keys: wacc, amortization_years, annualization_method (linear / crf), road_detour_factor |

### Ingestion principles: template + client data

We usually receive a **half-filled template** and **raw client files**. The detailed rules the AI must
follow are in [`docs/rules/ingestion_rules.md`](../rules/ingestion_rules.md) (written by Andoni).

- **Default priority**: `client_raw` > `template` > `assumption`. Configurable per table.
- Each source file is described in `config/mapping.yaml`: file → sheet, source column → target field, unit, transformations.
- When two sources contradict each other, the gap is **reported** (`_conflicts`, then VALIDATION_LOG). A conflict is never settled silently.
- Distances are computed as haversine × detour factor, unless a lane exists.
- **Site master**: the `sites` sheet of the template (identifiers BTL_xxx / DST_xxx / DC_xxx). Free-text labels in client files ("Glasgow Plant", "ARVENTIS - GLASGOW"…) are matched automatically; labels that cannot be matched (e.g. an internal code like "KMK") go in the correspondence table `config/site_aliases.csv`.
- **Units**: volumes in bottles, 9 L cases or hl → converted into bottles with the product's average bottle size (`config/reference/vocabulary.yaml`). If the bottle size is unknown, 0.75 L is used and the conversion is flagged.
- **No silent completion**: a missing value stays missing unless a rule of `config/assumptions.yaml` applies; every assumption applied is listed in VALIDATION_LOG for validation.
- **Control sheets** of the consolidated Excel: `_conflicts`, `_issues`, `_sources`, `_lineage`.

---

## 3. Quality checks (P2)

| Family | Examples |
|---|---|
| Completeness | Required field missing, cost table row missing for a region, site without fixed cost |
| Master data | Product used in volumes but absent from `products`, identifier pointing to nothing |
| Consistency | Baseline ≠ demand per product, aged product on a site without aged lines, production > capacity |
| Values | Negative or zero cost or volume, unusual value (robust z-score), bottle size out of bounds |
| Sources | Template ↔ client contradictions (`_conflicts`), ingestion issues (`_issues`) |

**Outputs**
- a score per table (share of rows without blocking or warning finding) and the share of values coming from the client / template / assumptions;
- a list of findings (severity *blocking / warning / info*) with a suggested action;
- **VALIDATION_LOG**: a single list of everything a human must confirm — missing data, assumptions applied, conflicts, unrecognised labels, anomalies — each with an owner (client / consultant), a status (*to_validate / validated / rejected / for_information*) and decision columns;
- sheets `VALIDATION_LOG`, `QA_summary`, `QA_findings` in the Excel + `qa_report.json` for the dashboard. Thresholds, severities and owners in `config/quality.yaml`.

**Guard rail**: on clean data, no check may be blocking (tested).
**Rule**: no optimisation is possible while a *blocking* finding remains.

---

## 4. Mathematical formulation (P4)

### Sets

| Symbol | Meaning |
|---|---|
| P | products (Brand × Quality) |
| S | bottling sites (existing + greenfield candidates) |
| L | lines; L_s is the set of lines of site s |
| K | distribution centres (DCs) |
| C | co-packers (option) |

### Variables

| Variable | Type | Meaning |
|---|---|---|
| x[p,l] | ≥ 0 | bottles of p bottled on line l |
| y[p,s,k] | ≥ 0 | flow of p from site s to DC k |
| o[s] | binary | site s is open |
| u[l] | binary | line l is active |
| t[p,s] | ≥ 0 | volume of p transferred out of site s |
| v[l] | binary | line l is converted clear ↔ aged (option) |

### Constraints

1. **Demand**: Σ_s y[p,s,k] = d[p,k] (demand aggregated at DC level).
2. **Flow conservation**: Σ_k y[p,s,k] = Σ_{l∈L_s} x[p,l].
3. **Capacity**: Σ_p x[p,l] ≤ cap[l] · u[l].
4. **Line ⇒ site**: u[l] ≤ o[s(l)].
5. **Clear / aged**: x[p,l] = 0 if the liquid type of p ≠ that of l. With the conversion option, the constraint becomes x[p,l] ≤ cap[l] · v[l] for incompatible pairs.
6. **Compatibility and rules of origin**: x[p,l] = 0 if the pair (p, s) is forbidden by the register.
7. **Transfers**: t[p,s] ≥ baseline[p,s] − Σ_{l∈L_s} x[p,l].
8. **Locks**: register constraints, e.g. o[s] = 1 (site cannot be closed) or Σ_{l∈L_s} x[p,l] ≥ min[p,s] (production kept).

### Objective (annual cost, EUR)

```
min   Σ_s F[s]·o[s]                                   site fixed costs
    + Σ_s A·Cclose[s]·(1 − o[s])                      closure (annualised)
    + Σ_l G[l]·u[l]                                   line fixed costs
    + Σ_{p,l} c[l]·κ[p]·x[p,l]                        conversion (site cost × complexity)
    + Σ_{p,l} dg[region(l), quality(p)]·x[p,l]        dry goods
    + Σ_{p,l} b[dist(p), s(l)]·lpb[p]·x[p,l]          bulk transport
    + Σ_{p,s,k} τ[s,k]·y[p,s,k]                       finished goods transport
    + Σ_{p,s} A·TC[p]·t[p,s]                          transfers (annualised)
    + Σ_l A·Cconv·v[l]                                line conversion (option)
    + greenfield / co-packing (option)
```

**Annualisation**

- `A = 1/n` with the linear method.
- `A = r(1+r)^n / ((1+r)^n − 1)` with the CRF method, r = WACC and n = period.

**Output KPIs**

- Total cost vs baseline (savings) and gross capex.
- Simple payback.
- Utilisation per line.
- Closed sites.
- Transferred volumes.

### Solver

Pyomo → **HiGHS** (open source). With about 1,000 product units × 120 lines, solving takes seconds to a few minutes.

---

## 5. Constraint register

Constraints are stored in a single versioned file, `config/constraints.yaml`.
They can be edited in three ways: the dashboard form, the chatbot (as a proposal only), or by hand.
**The solver only reads constraints with `status: validated`.**

```yaml
- id: C001
  type: liquid_segregation        # structural rule, always active
  description: "Clear and aged products never share a line"
  status: validated
  source: project_rule

- id: C002
  type: origin_rule
  scope: {category: Whisky, origin_tag: single_malt_scotch}
  allowed_regions: [Scotland]
  status: proposed
  source: chatbot
  rationale: "Must be bottled in Scotland — to be confirmed legally"

- id: C003
  type: site_lock_open
  scope: {site_id: BTL_012}
  status: validated
  source: user_ui

- id: C004
  type: min_production
  scope: {product_id: PRD_0014, site_id: BTL_003}
  min_share: 0.5
  status: proposed
  source: user_ui
```

**Planned types**: `liquid_segregation`, `origin_rule`, `forbid_product_site`, `site_lock_open`, `site_force_close`, `min_production`, `max_production`, `max_capex`, `enable_greenfield`, `enable_copacking`, `enable_line_conversion`.

---

## 6. Assumptions (dedicated dashboard page)

Each assumption is stored in `config/assumptions.yaml` with its value, rationale and owner, and listed in VALIDATION_LOG.
**Examples**:

- complexity coefficient by quality (Original 1.0; Premium 1.3; Flavours 1.15);
- labour cost index by country;
- road detour factor;
- WACC;
- annualisation period;
- transfer cost per bottle.

---

## 7. Fictional data

- Fictional group "Maison Arventis Spirits". No resemblance to any real client.
- **Volumes**:
  - 35 bottling sites (101 lines), 12 distilleries, 20 DCs;
  - 212 brands × up to 3 qualities = 377 products;
  - 130 countries, 900 M bottles.
- **Deliberate pollution**:
  - mixed units (bottles / 9 L cases / hl, EUR / kEUR, €/L/km / €/hl/km);
  - site names spelled differently across files, plus one internal code;
  - countries as ISO2 / ISO3 / English / French names;
  - missing values, duplicates, total and subtotal rows, negative signs;
  - partial site P&L;
  - half-filled template that contradicts the raw files for some sites.

---

## 8. Architecture and phases

```
manufacturing-footprint-redesign-tool/
├── CLAUDE.md                 # rules for Claude / Copilot
├── backend/
│   ├── ingestion/            # P1  mapping.yaml → consolidated Excel
│   ├── quality/              # P2  checks + QA report + validation log
│   ├── model/                # data contract; P3 constraint register, assumptions, costs
│   ├── optimization/         # P4  Pyomo + HiGHS
│   ├── api/                  # P5  FastAPI
│   └── chatbot/              # P6  optional LLM → constraint proposals
├── frontend/                 # P5  React + Vite + TypeScript
├── config/                   # mapping, site aliases, assumptions, quality, constraints
├── data/
│   ├── raw/                  # "messy" fictional client files
│   ├── templates/            # data-collection templates
│   ├── consolidated/         # consolidated Excel
│   └── truth/                # clean truth (tests only)
├── demo_data_generator/      # P1
├── notebooks/                # step-by-step walkthroughs
├── tests/
└── docs/  specs/  rules/
```

| Phase | Deliverable | Acceptance criterion |
|---|---|---|
| P0 | This spec, repo structure, CLAUDE.md | Validated by Andoni |
| P1 | Fictional data generator + ingestion | Consolidated Excel produced in one command, every value traced to its source |
| P2 | Quality checks + validation log | Every deliberate defect detected; everything to validate listed |
| P3 | Constraint register + assumptions + cost model | Baseline cost recomputed and consistent |
| P4 | Optimisation | Run < 5 min, feasible solution, savings explained by lever |
| P5 | API + dashboard (Data, Quality, Assumptions, Constraints, Results / map pages) | Run launched from the UI |
| P6 | Chatbot (optional, can be disabled) | Proposes constraints, applies nothing without validation |
| P7 | DC / hub extension, customs duties, multi-period | — |
