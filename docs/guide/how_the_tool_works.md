# How the tool works — a guide for the consultant

> Audience: the tool lead (and any consultant taking over the tool). No programming knowledge assumed.
> Fictional data only. Last update: 2026-12-22 (menu, pages and data folder: see README "Start here" and the playbook).

Contents
1. The chain, in one page
2. What is saved when you use the dashboard
3. What "server", FastAPI and React mean here
4. YAML in five minutes
5. From a constraint you validate to an equation in the model
6. How Pyomo builds the model, step by step
7. Determinism: same data + same model ⇒ same result
8. How to check all this yourself
9. Glossary
10. Center of Gravity: an ideal footprint from demand and benchmarks

---

## 1. The chain, in one page

```
client files (data/raw) + template            config/mapping.yaml, assumptions.yaml, site_aliases.csv
        │
        ▼  python -m backend.ingestion.run
data/consolidated/consolidated.xlsx            one sheet per table + _lineage (origin of every value)
        │
        ▼  python -m backend.quality.run       config/quality.yaml, config/validation_decisions.csv
VALIDATION_LOG, QA sheets, qa_report.json      what a human must confirm; status ok / warning / blocking
        │
        ▼  python -m backend.model.run         config/constraints.yaml, config/cost_model.yaml
data/model/model_review.xlsx                   READINESS, constraints and their effect, baseline cost
        │
        ▼  python -m backend.optimization.run  config/optimisation.yaml, config/scenarios.yaml
data/scenarios/<run_id>/                       results.xlsx, results.json, model.lp.gz, constraints_snapshot.yaml,
                                               meta.json (run_id = scenario + date-time: one folder per run)
        │
        ▼  python -m backend.api.run
dashboard (http://127.0.0.1:8000)              reads all of the above; writes decisions and constraints
```

Every step **reads files and writes files**. Nothing is hidden in memory between steps: you can open any
intermediate result in Excel. The rules live in `config/` (text files you can read and edit); the code in
`backend/` does not change from one client to another.

---

## 2. What is saved when you use the dashboard

| You do, in the dashboard | Written to | Takes effect |
|---|---|---|
| Validate / reject an item of the validation log | `config/validation_decisions.csv` (one line per item, with who and when) | Shown at once; re-applied at every quality run. **It records a decision, it never changes the data.** |
| Change the status or value of a constraint | `config/constraints.yaml` (the line is edited in place, comments kept; a `last_change` line records who / when / what) | At the next model review / optimisation run |
| Propose a new constraint | `config/constraints.yaml`, always with `status: proposed` | Previewed in the review; applied only once you set it to `validated` |
| Click "Run data pipeline" / "Run optimisation" | The same files as the terminal commands | When the job ends (its log is shown) |
| Upload client files (Project & Data) | `data/raw/<file>` — refused if the name is not a plain `.xlsx` / `.csv` name or the file is over 50 MB; an existing file is replaced only after you confirm | A new file is read only once `config/mapping.yaml` has an entry for it (the page says "not used by the mapping") |
| Include / exclude a delivery (e.g. `round2`) | `config/project.yaml` (`excluded_deliveries`) | At the next data pipeline run (the terminal flag `--exclude-delivery` still overrides it) |
| Correct one value (Data page, with your name and a reason) | `config/manual_corrections.csv` (one line per correction, history kept) | At the next data pipeline run: the value is replaced, `_lineage` says who / why / what it replaced, VALIDATION_LOG lists it as `manual_correction` (rule A21, proposed) |
| Approve the baseline (Baseline page) | `data/baselines/<id>/` — `meta.json` (name, author, date, checklist, data fingerprint, `provisional` if READINESS = NO) + copies of the consolidated Excel and model review | At once; the page then says whether the current data is still the approved one |

So yes: you validate in the dashboard, then re-run the optimisation, and the new run uses what you saved.
Because everything is in files, it is also visible in Git (Source Control in VS Code shows exactly which
line of `constraints.yaml` changed), and it can be undone.

Two safeguards:
- the dashboard can only write the files listed above and launch the same commands as the terminal;
- a change is checked **before** it is written, with the same rules as the solver (e.g. a utilisation of 1.7
  is refused, the file stays untouched).

If you also type decisions in the Excel VALIDATION_LOG sheet, both are kept; when the same item was decided in
both places, the most recent decision wins.

---

## 3. What "server", FastAPI and React mean here

The dashboard has two halves that talk to each other:

```
 your browser (Safari)                      a Python program on your Mac
 ┌───────────────────────────┐   HTTP     ┌──────────────────────────────────────────┐
 │ React app (the screens)   │ ─────────▶ │ FastAPI (the "server")                    │
 │ frontend/  (TypeScript)   │ ◀───────── │ backend/api/  (Python)                    │
 │ tables, map, charts       │   JSON     │ reads data/…, writes config/…, runs jobs  │
 └───────────────────────────┘            └──────────────────────────────────────────┘
```

- **Server**: here, simply a Python program that waits for requests and answers them. It runs **on your own
  computer** (address `127.0.0.1` = "this machine"), not on the internet; nobody else can reach it. It lives as
  long as the terminal where you typed `python -m backend.api.run` stays open.
- **FastAPI**: the Python library used to write that server. Each "endpoint" is a small Python function, for
  example `GET /api/scenarios/opti` → reads `data/scenarios/opti/results.json` and sends it back.
  The full list, with a "try it" button, is at http://127.0.0.1:8000/docs.
- **React**: the JavaScript library used to draw the screens in the browser. React itself saves nothing:
  when you click "Save", the screen sends the change to FastAPI, and **FastAPI writes the file**.
- **TypeScript**: JavaScript with types, so mistakes are caught when the dashboard is built.
  The built version (`frontend/dist`) is shipped in the repo, so you do not need Node.js to use it.

---

## 4. YAML in five minutes

YAML is a plain-text format for settings, made to be read by humans. Indentation (spaces) shows what belongs
to what; `#` starts a comment; `-` starts an item of a list.

```yaml
# a comment — ignored by the program
- id: C014                          # one constraint = one list item
  type: max_line_utilisation
  description: "Bottling lines are filled to at most 85% of their annual capacity"
  value: 0.85                       # a number
  status: validated                 # proposed | validated | disabled | rejected
  scope: {country: FR}              # a small dictionary on one line
```

Files in YAML: `config/mapping.yaml` (which client file feeds which table), `assumptions.yaml`,
`quality.yaml`, `constraints.yaml`, `cost_model.yaml`, `optimisation.yaml`, `scenarios.yaml`. If a file is
malformed, the program says which line; an unreadable constraint is never applied (it appears as blocking in
the model review).

---

## 5. From a constraint you validate to an equation in the model

Three places show what a constraint does:
1. **Model review** (`data/model/model_review.xlsx`, sheet CONSTRAINTS; dashboard page *Constraints*): the
   effect on the data — products and sites in scope, number of product × line pairs forbidden, checks
   (e.g. "minimum above the usable capacity").
2. **Results, sheet MODEL**: each block of the model, how many variables / equations it holds and which
   constraint it comes from.
3. **`data/scenarios/<run_id>/model.lp.gz`**: the exact equations sent to the solver, in plain text (open it with
   any text editor after unzipping). Names are readable: `x(PRD_0136_BTL_015_L2)`, `c_u_capacity(BTL_001_L1)_`.

### The variables (what the solver decides)

| Symbol | Meaning | Type |
|---|---|---|
| x[p,l] | bottles of product p bottled on line l | ≥ 0 |
| y[p,s,k] | bottles of p shipped from site s to distribution centre k | ≥ 0 |
| o[s] | site s open | 0 or 1 |
| u[l] | line l active | 0 or 1 |
| t[p,s] | bottles of p moved out of the site where it is bottled today | ≥ 0 |

### Constraint types → equations

| Type (register) | Example | What happens in the model | Code |
|---|---|---|---|
| `liquid_segregation` | C001 gold ≠ crystal | The pair (aged product, clear line) **gets no variable x** at all: it cannot be used | `constraints.py` → `forbidden`; `model.py` `build_instance` |
| `origin_rule` (bottle_in) | C002 single malt in Scotland | Same: no x for lines outside the zone. `distill_in` is a data check (distilleries are fixed) | idem |
| `forbid_product_site` | — | Same: no x for those pairs | idem |
| `site_lock_open` | C006 French sites | o[s] fixed to 1 | `build_model`, `m.o[s].fix(1)` |
| `site_force_close` | — | o[s] fixed to 0 | idem |
| `min_production` | C007 Kelavell Gin in Verona | Σ x[p,l] over the lines of the sites ≥ share × demand of p | `m.bounds` |
| `max_production` | — | Σ x[p,l] over the sites ≤ share × demand | `m.bounds` |
| `min_site_volume` | C013 French sites keep 50 % | Σ_p Σ_{l∈s} x[p,l] ≥ 50 % × today's volume of s | `m.site_volume` |
| `max_line_utilisation` | C014 85 % | Σ_p x[p,l] ≤ 0.85 × capacity[l] × u[l] | `m.capacity` |
| `max_closures` | C009 (opti: 8) | Σ_s (1 − o[s]) ≤ 8 | `m.max_closures` |
| `max_capex` | C008 | closure + transfer costs ≤ limit | `m.max_capex` |
| options (`enable_…`) | C010–C012 | Not modelled in V1: the run refuses to start if one is validated | `OptionNotAvailable` |

The structural equations, always present:

| Block | Equation | Why |
|---|---|---|
| demand | Σ_s y[p,s,k] = demand[p,k] | every DC receives what its markets buy |
| conservation | Σ_k y[p,s,k] = Σ_{l∈s} x[p,l] | a site ships what it bottles |
| capacity | Σ_p x[p,l] ≤ ū × capacity[l] × u[l] | a stopped line bottles nothing (u = 0), an active one up to its usable capacity |
| line_site | u[l] ≤ o[site of l] | a line can run only if its site is open |
| transfer | t[p,s] ≥ baseline[p,s] − Σ_{l∈s} x[p,l] | volume that leaves a site is counted (and paid) as a transfer |

### The objective (what is minimised, EUR per year)

```
  Σ site fixed cost × o[s]                     paid once if the site is open, whatever the volume
+ Σ annualised closure cost × (1 − o[s])       paid if the site is closed
+ Σ line fixed cost × u[l]                     paid once if the line runs
+ Σ (line variable cost × complexity) × x      conversion
+ Σ dry goods cost (region, quality) × x
+ Σ bulk transport cost (distillery → site) × x
+ Σ finished-goods cost (site → DC) × y
+ Σ annualised transfer cost × t
```

Fixed costs are paid through o and u, not per bottle: this is what lets the solver see **absorption** — closing a
site removes its whole fixed cost, and the sites that take its volume spread their own fixed costs over more
bottles. All unit costs come from one function, `backend/model/costs.py::unit_costs()`, the same one that
computes today's (baseline) cost; a check in every run proves both agree (SUMMARY: "Baseline check PASS").

### A complete example you can read

The test instance of `tests/test_optimisation.py` (2 sites A, B; lines A1 clear, A2 aged, B1 clear; 3 products;
2 DCs) gives this LP file (condensed: one example line per family) — the real model is the same, only bigger (≈ 120,000 variables):

```
min obj:  +20 ONE_VAR_CONSTANT  +90 o(A) +90 o(B)  +10 u(A1) +10 u(A2) +10 u(B1)
          +1 x(P1_A1) +2 x(P1_B1) +1 x(P2_A1) +2 x(P2_B1) +1 x(P3_A2)
          +0.5 y(P1_A_K1) +1 y(P1_B_K1) +1 y(P2_A_K2) +0.5 y(P2_B_K2) +0.5 y(P3_A_K1)
          +0.2 t(P1_B) +0.2 t(P2_A) +0.2 t(P3_A)
s.t.
c_e_demand(P1_K1)_:        +1 y(P1_A_K1) +1 y(P1_B_K1) = 30
c_e_conservation(P1_A)_:   -1 x(P1_A1) +1 y(P1_A_K1) = 0
c_u_capacity(A1)_:         -100 u(A1) +1 x(P1_A1) +1 x(P2_A1) <= 0
c_u_line_site(A1)_:        -1 o(A) +1 u(A1) <= 0
c_u_transfer(P1_B)_:       -1 x(P1_B1) -1 t(P1_B) <= -30
… (one line per product, site, line, DC)
binary  o(A) o(B) u(A1) u(A2) u(B1)
```

How to read it: `c_e_` = equality, `c_u_` = "≤". Pyomo moves every term to the left. The site fixed cost (100)
and the annualised closure cost (10) are merged: 100·o + 10·(1 − o) = **90·o + 10**, hence `+90 o(A)` and a
constant (20 = 10 + 10). Note that `x(P3_B1)` does not exist: P3 is aged and B1 is a clear line (C001).

---

## 6. How Pyomo builds the model, step by step

Pyomo is a Python library to **write** an optimisation model; HiGHS is the program that **solves** it.
The code is `backend/optimization/model.py`; the order is:

1. **Instance** (`build_instance`) — collects, from the consolidated data, the compiled register and
   `unit_costs()`: the sites and lines, the allowed product × line pairs with their unit costs, the demand by
   DC, the finished-goods lanes, today's allocation, the validated bounds and limits. Nothing is filled in: a
   missing input stops the run (or, in demo mode, is left out and listed on the EXCLUSIONS sheet).
2. **Sets** — the lists the variables are indexed on (`m.S` sites, `m.L` lines, `m.X` allowed pairs,
   `m.Y` useful site → DC lanes, `m.T` today's product × site). Their order is fixed by the data tables.
3. **Variables** — `m.x`, `m.y`, `m.o`, `m.u`, `m.t` (table in section 5).
4. **Objective** — eight named components (`m.cost[...]`), summed in `m.obj`. Naming them is what allows the
   SAVINGS_BY_LEVER sheet.
5. **Constraints** — one Pyomo block per family (`m.demand`, `m.conservation`, `m.capacity`, …), then the
   validated rules (locks, bounds, site volumes, limits).
6. **Solve** (`solve`) — Pyomo turns everything into a matrix (one row per equation, one column per
   variable) and hands it to HiGHS with the settings of `config/optimisation.yaml`.
7. **HiGHS** — solves the relaxed problem (0/1 variables allowed to be fractional) with the simplex method,
   which gives a lower bound; then explores open/closed combinations (branch and bound) and keeps the best
   feasible plan. It stops when the plan is proven within the **MIP gap** of the best possible (1 %), or at
   the time limit.
8. **Reading the solution** (`_read`) — values of x, y, o, u, t → the result tables.
9. **Alternatives** (`exclude_footprint`) — adds one equation "at least one site must change status compared
   with the previous solution" and solves again; kept if within 1 % of the best.

Sizes on the fictional data: ≈ 16,000 x, ≈ 105,000 y, 35 o, 103 u, ≈ 400 t; ≈ 14,000 equations.

---

## 7. Determinism: same data + same model ⇒ same result

What is guaranteed, and how it is checked:

| Step | Deterministic? | How we know |
|---|---|---|
| Ingestion, quality, costs | Yes — no randomness; the demo data generator uses fixed seeds | Tests compare with the truth |
| Building the model | Yes — sets follow the order of the data tables; Python sets are only used for "is it in?" tests, or sorted | Test `test_model_identical_across_processes`: the model is built in two Python processes with different hash seeds; the LP files are byte-identical |
| Solving | Yes, under conditions below — HiGHS runs with a fixed `random_seed: 0` | Test `test_same_model_same_solution`; and two full runs of *opti* gave the same cost (1,304,611,083 €), the same sites and the same flows, to the bottle |

Every result carries its **fingerprints** (SUMMARY sheet):
- *Data fingerprint* — SHA-256 of the consolidated tables;
- *Register fingerprint* — SHA-256 of the constraint register used;
- *Model fingerprint* — SHA-256 of the LP file (the equations themselves);
- *Solver* — HiGHS version, seed, threads.

Two runs with the same four values give the same model. The result is then the same **provided that**:
1. **no solve stopped on the clock.** The solver stops either on the MIP gap (normal case) or after
   `max_nodes` branch-and-bound nodes — both happen at exactly the same point on every run. The time limit
   (`time_limit_s`, 30 min per solve) is only a safety net: a solve stopped by the clock depends on how fast the
   machine is at that moment, so its result can change from one run to the next. SUMMARY "Reproducible" checks
   **every** solve of the scenario (best and alternatives) and says "NOT GUARANTEED" if one was stopped by the
   clock; the dashboard shows it in red.
   *Seen on 2026-10-22: two runs of "bold" on a laptop gave different results because, with the former
   5-minute limit, some solves were stopped by the clock (the second run took 15 min = 3 × 5 min). Hence the
   node budget and the 30-minute safety net.*
2. the same solver version is installed — `requirements.txt` pins `highspy==1.15.1` and `pyomo==6.10.1`;
3. the settings in `config/optimisation.yaml` are the same (gap, node budget, seed, threads).

**Same machine vs another machine.** On one machine, conditions 1–3 give identical results. On another
processor (e.g. a Mac vs a Linux server) the floating-point arithmetic can differ in the last digits, and the
solver may then pick another of several near-equivalent plans (all within the 1 % gap). Both are correct;
they are not byte-identical. For an engagement: compute the reference numbers on one machine, keep the result
files with their fingerprints, and re-run on that machine.

**Check it in one command** (or with the "Check reproducibility" button of the dashboard):

```bash
python -m backend.optimization.check --scenario bold      # runs it twice, compares everything
```

It runs the scenario twice in temporary folders and compares, for every variant: the fingerprints, the solver
status, the annual cost, the sites closed and the full production plan (bottles per product and line). It
answers IDENTICAL or DIFFERENT, with the cause.

What determinism does **not** mean: the solution is proven to be within 1 % of the true optimum, not the
unique optimum. When two footprints cost almost the same (e.g. closing one of two similar sites, +0.02 %), the
solver returns one of them — always the same one for the same inputs — and the *alternatives* show the others.
That is why the near-optimal alternatives are part of the results: they show what is a real decision and what
is a tie.

---

## 8. How to check all this yourself

- **Which rules were applied?** Results → sheet CONSTRAINTS (and `constraints_snapshot.yaml` next to the
  results: the exact register used, including the scenario's overrides).
- **What does the model contain?** Results → sheet MODEL (blocks, sizes, origin).
- **What are the exact equations?** `data/scenarios/<run_id>/model.lp.gz` — search for a site or a product name.
- **Is the cost model consistent?** SUMMARY → "Baseline check": today's allocation costed with the optimisation's
  objective equals the baseline cost of the model review (within 1 %).
- **Same result as last time?** Compare the fingerprints and the annual cost in SUMMARY.
- **Everything at once**: `python -m pytest` (≈ 100 tests, ~8 minutes).
- **Step by step**: notebooks `01` → `04` in `notebooks/`.

---

## 9. Glossary

| Term | Meaning |
|---|---|
| MILP | Mixed-integer linear programme: linear equations, some variables 0/1 (open / closed) |
| Pyomo | Python library to write the model |
| HiGHS | Open-source solver that solves it |
| LP file | Text file listing the objective and every equation of the model |
| MIP gap | Distance between the plan found and the best possible bound; 1 % = proven within 1 % of the optimum |
| Branch and bound | How the solver explores open / closed combinations without trying them all |
| Baseline | Today's footprint and allocation, costed with the same rules |
| Absorption | Fixed costs spread over more bottles when a site is better filled |
| Fingerprint (SHA-256) | A 64-character code computed from a file: identical code ⇔ identical content |
| FastAPI | Python library for the local server of the dashboard |
| React | JavaScript library for the dashboard screens |
| YAML | Plain-text format of the settings in `config/` |

---

## 10. Center of Gravity: an ideal footprint from demand and benchmarks

Early in an engagement the client's costs are incomplete, but the demand by market is usually known. The
**Center of Gravity** page answers: *if we started from scratch, how many plants, where, and how big?*

1. **Benchmarks** (`data/benchmarks/benchmarks.xlsx`): a generic database collected by the team — labour, energy,
   real estate, site archetypes (capex, overhead, staffing, m² per million bottles, line size), energy norms and
   transport rates — **not client data**. Download the empty template from the page (or
   `python -m backend.location.benchmarks --template`), fill it, save it at that path. Every row needs a source, a
   year, a currency and a confidence. The page lists what is missing or odd; a blocking point stops the run.
   For the demo, `python -m demo_data_generator.benchmarks` writes a fictional one.
2. **Candidates** are generated by the tool, one per benchmark location (a representative city per country or
   region): you do not type them.
3. **The model** (`config/center_of_gravity.yaml`) chooses the sites and their number of lines ("modules") to
   serve the whole demand at the lowest annual cost: site overhead + annualised capex + labour + energy +
   transport. A site is worth opening when the transport it saves exceeds its fixed costs. You can impose the
   number of sites.
4. **Transport only** is the textbook Center of Gravity (distance × volume, fixed number of sites): a sanity check
   — if it lands far from the full-cost answer, labour and capex differences are driving the result.
5. **Results** (`data/center_of_gravity/<run>/results.xlsx`): sites, size, markets served, cost split, the
   benchmark sources used, and what was left out. It is a **direction**, not a business case: duties, tax,
   local siting criteria and the existing network are not in it (the existing network with greenfield options is
   the next step).

Commands: `python -m backend.location.run`, `--n-sites 6`, `--transport-only --n-sites 6`. A run takes seconds.
