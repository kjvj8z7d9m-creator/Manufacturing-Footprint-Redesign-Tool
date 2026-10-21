# Manufacturing Footprint Redesign Tool

Manufacturing footprint optimisation tool (spirits bottling): ingestion → data quality & validation → constraints → optimisation (Pyomo + HiGHS) → React dashboard.

Training version — **100% fictional data** (invented group "Maison Arventis Spirits").

- Spec: [`docs/specs/00_scoping.md`](docs/specs/00_scoping.md)
- Ingestion rules (owned by Andoni): [`docs/rules/ingestion_rules.md`](docs/rules/ingestion_rules.md)
- Rules for the AI writing code: [`CLAUDE.md`](CLAUDE.md)
- **How the tool works** (dashboard, YAML, constraints → equations, Pyomo, determinism): [`docs/guide/how_the_tool_works.md`](docs/guide/how_the_tool_works.md)

## Progress
- [x] P0 — Scoping
- [x] P1 — Fictional data + ingestion
- [x] P2 — Data quality + validation log
- [x] P3 — Constraints, assumptions, cost model
- [x] P4 — Optimisation
- [x] P5 — API + dashboard
- [ ] P6 — Chatbot

## Setup (once)
In the VS Code terminal, at the project root:
```bash
python3 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

## Run
```bash
python -m demo_data_generator.messy           # round 1: fictional client files in data/raw (01–07) and data/templates
python -m demo_data_generator.client_answers  # round 2: the client's answers to the validation log (data/raw/08)
python -m backend.ingestion.run               # builds data/consolidated/consolidated.xlsx
python -m backend.quality.run                 # adds VALIDATION_LOG, QA_summary, QA_findings + qa_report.json
python -m backend.model.run                   # constraint register + cost model → data/model/model_review.xlsx
python -m backend.optimization.run --all      # scenarios now / opti / bold (about 10 min) → data/scenarios/<name>/
python -m pytest                              # checks that everything works (about 8 min)
```
Round-1 view only (before the client's answers): `python -m backend.ingestion.run --exclude-delivery round2`.

One scenario: `python -m backend.optimization.run --scenario opti` (scenarios are defined in `config/scenarios.yaml`;
each also searches up to 2 near-optimal alternatives — other footprints within 1 % of the best).
The optimisation refuses to run while READINESS = NO; `--allow-not-ready` is for demos only (results stamped
NOT VALIDATED DATA).

Guided tour: open `notebooks/01_ingestion.ipynb`, `02_quality.ipynb`, `03_constraints_and_costs.ipynb`, then
`04_optimisation.ipynb` in VS Code.

## Dashboard (P5)
In the VS Code terminal, at the project root, with the virtual environment activated
(`source .venv/bin/activate` — Windows: `.venv\Scripts\activate`):
```bash
python -m backend.api.run                     # opens http://127.0.0.1:8000 in your browser
```
Keep the terminal open while you use the dashboard (Ctrl+C stops it). The built dashboard is in the repo
(`frontend/dist`): no Node.js needed. If port 8000 is taken: `python -m backend.api.run --port 8001`.
If the page says "dashboard not built", sync the repo (or rebuild it: `cd frontend && npm install && npm run build`).

Pages: **Overview** (readiness, run the pipeline / the optimisation), **Data** (tables + where each value comes
from), **Quality** (validation log, decisions saved to `config/validation_decisions.csv`), **Assumptions**,
**Constraints** (change a status or a value, propose a new rule — it starts as *proposed*), **Results & map**
(now / opti / bold, near-optimal alternatives, savings by lever, sites, transfers, map of sites and flows).
To change the dashboard's code (Node.js 20+): `python -m backend.api.run` in one terminal, `cd frontend && npm run dev` in another
(http://localhost:5173). The API documentation is at http://127.0.0.1:8000/docs. No LLM key needed.

## What to validate
Open the consolidated Excel, sheet **VALIDATION_LOG**: every missing value, assumption, conflict and
unrecognised label, with an owner (client / consultant) and a status to set (to_validate → validated / rejected).
Your decisions are kept in `config/validation_decisions.csv` and re-applied at every run, so you can change them later.

## Business rules and costs
- Constraints: `config/constraints.yaml` (only `status: validated` ones are applied).
- Cost model rules: `config/cost_model.yaml`; completion assumptions: `config/assumptions.yaml`.
- Review: `data/model/model_review.xlsx` — READINESS says whether the optimisation may run.
- Optimisation settings (time limit, MIP gap): `config/optimisation.yaml`.
- Results: `data/scenarios/<scenario>/results.xlsx` — SUMMARY, SAVINGS_BY_LEVER, SITES, LINES, ALLOCATION, FLOWS.

## Layout
| Folder | Content |
|---|---|
| `config/` | Everything that changes from one client to another: `mapping.yaml` (which file → which table), `site_aliases.csv` (site correspondence table), `assumptions.yaml`, `quality.yaml`, vocabulary and country master |
| `backend/model/schemas.py` | The data contract: the tables of the consolidated Excel |
| `backend/ingestion/` | Reading, normalisation, merging of sources, traceability |
| `backend/quality/` | Quality checks, validation log and decisions |
| `backend/model/constraints.py`, `costs.py` | Constraint register compiler; cost model (fixed-cost absorption) |
| `backend/optimization/` | The MILP (Pyomo + HiGHS), baseline check, scenarios, near-optimal alternatives |
| `backend/api/` | FastAPI for the dashboard (reads the pipeline outputs; writes decisions and the register; launches runs) |
| `frontend/` | React + Vite + TypeScript dashboard (map: react-leaflet, charts: recharts) |
| `demo_data_generator/` | Fictional data generation ("truth", a "messy" round 1, then the client's round-2 answers) |
| `data/raw`, `data/templates` | What the client sends |
| `data/consolidated` | The consolidated Excel |
| `data/scenarios` | Optimisation results, one folder per scenario |
| `data/truth` | The truth, for tests only |
| `notebooks/` | Step-by-step walkthroughs (the code stays in `backend/`) |
| `tests/` | Automated tests |
| `docs/` | Spec and ingestion rules |
