# Manufacturing Footprint Redesign Tool

Manufacturing footprint optimisation tool (spirits bottling): ingestion → data quality & validation → constraints → optimisation (Pyomo + HiGHS) → React dashboard.

Training version — **100% fictional data** (invented group "Maison Arventis Spirits").

- Spec: [`docs/specs/00_scoping.md`](docs/specs/00_scoping.md)
- Ingestion rules (owned by Andoni): [`docs/rules/ingestion_rules.md`](docs/rules/ingestion_rules.md)
- Rules for the AI writing code: [`CLAUDE.md`](CLAUDE.md)

## Progress
- [x] P0 — Scoping
- [x] P1 — Fictional data + ingestion
- [x] P2 — Data quality + validation log
- [x] P3 — Constraints, assumptions, cost model
- [ ] P4 — Optimisation
- [ ] P5 — API + dashboard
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
python -m demo_data_generator.messy   # (re)generates the fictional client files in data/raw and data/templates
python -m backend.ingestion.run       # builds data/consolidated/consolidated.xlsx
python -m backend.quality.run         # adds VALIDATION_LOG, QA_summary, QA_findings + qa_report.json
python -m backend.model.run           # constraint register + cost model → data/model/model_review.xlsx
pytest                                # checks that everything works
```
Guided tour: open `notebooks/01_ingestion.ipynb`, `02_quality.ipynb`, then `03_constraints_and_costs.ipynb` in VS Code.

## What to validate
Open the consolidated Excel, sheet **VALIDATION_LOG**: every missing value, assumption, conflict and
unrecognised label, with an owner (client / consultant) and a status to set (to_validate → validated / rejected).
Your decisions are kept in `config/validation_decisions.csv` and re-applied at every run, so you can change them later.

## Business rules and costs
- Constraints: `config/constraints.yaml` (only `status: validated` ones are applied).
- Cost model rules: `config/cost_model.yaml`; completion assumptions: `config/assumptions.yaml`.
- Review: `data/model/model_review.xlsx` — READINESS says whether the optimisation may run.

## Layout
| Folder | Content |
|---|---|
| `config/` | Everything that changes from one client to another: `mapping.yaml` (which file → which table), `site_aliases.csv` (site correspondence table), `assumptions.yaml`, `quality.yaml`, vocabulary and country master |
| `backend/model/schemas.py` | The data contract: the tables of the consolidated Excel |
| `backend/ingestion/` | Reading, normalisation, merging of sources, traceability |
| `backend/quality/` | Quality checks, validation log and decisions |
| `backend/model/constraints.py`, `costs.py` | Constraint register compiler; cost model (fixed-cost absorption) |
| `demo_data_generator/` | Fictional data generation ("truth", then a "messy" version) |
| `data/raw`, `data/templates` | What the client sends |
| `data/consolidated` | The consolidated Excel |
| `data/truth` | The truth, for tests only |
| `notebooks/` | Step-by-step walkthroughs (the code stays in `backend/`) |
| `tests/` | Automated tests |
| `docs/` | Spec and ingestion rules |
