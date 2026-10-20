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
- [ ] P3 — Constraints, assumptions, cost model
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
pytest                                # checks that everything works
```
Guided tour: open `notebooks/01_ingestion.ipynb` then `notebooks/02_quality.ipynb` in VS Code.

## What to validate
Open the consolidated Excel, sheet **VALIDATION_LOG**: every missing value, assumption, conflict and
unrecognised label, with an owner (client / consultant) and a status to set (to_validate → validated / rejected).

## Layout
| Folder | Content |
|---|---|
| `config/` | Everything that changes from one client to another: `mapping.yaml` (which file → which table), `site_aliases.csv` (site correspondence table), `assumptions.yaml`, `quality.yaml`, vocabulary and country master |
| `backend/model/schemas.py` | The data contract: the tables of the consolidated Excel |
| `backend/ingestion/` | Reading, normalisation, merging of sources, traceability |
| `backend/quality/` | Quality checks and validation log |
| `demo_data_generator/` | Fictional data generation ("truth", then a "messy" version) |
| `data/raw`, `data/templates` | What the client sends |
| `data/consolidated` | The consolidated Excel |
| `data/truth` | The truth, for tests only |
| `notebooks/` | Step-by-step walkthroughs (the code stays in `backend/`) |
| `tests/` | Automated tests |
| `docs/` | Spec and ingestion rules |
