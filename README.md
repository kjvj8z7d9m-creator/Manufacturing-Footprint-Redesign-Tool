# Manufacturing Footprint Redesign Tool

Manufacturing footprint optimisation tool (spirits bottling): client data → data quality & validation → baseline →
constraints → optimisation (Pyomo + HiGHS) → scenarios, map, PowerPoint pack — in a React dashboard.
Training version — **100 % fictional data** (invented group "Maison Arventis Spirits").

## Start here — which document for what

| I want to… | Read |
|---|---|
| Start the tool on my computer | [Start](#start-one-command) below — then **Tutorial** at the bottom of the menu (step by step, with screenshots) |
| Run a new client project from scratch (copy, data folder / OneDrive, folder map, what to adapt, run order, checklist) | [`docs/guide/new_project_playbook.md`](docs/guide/new_project_playbook.md) |
| Understand how the tool works (pages, YAML, constraints → equations, solver, determinism, Center of Gravity) | [`docs/guide/how_the_tool_works.md`](docs/guide/how_the_tool_works.md) |
| Switch on the AI assistant (constraints, ingestion, imports) | [`docs/guide/ai_assistant.md`](docs/guide/ai_assistant.md) |
| **Update the corporate repository from the development one** (commands to copy) | [`docs/guide/transfer_to_corporate.md` §6](docs/guide/transfer_to_corporate.md#6-update-the-corporate-repository-from-the-development-one) |
| Install the tool for the first time in the corporate environment | [`docs/guide/transfer_to_corporate.md`](docs/guide/transfer_to_corporate.md) |
| Know what the engine may and may not do with client data (rules A01–A2x, owned by the tool lead) | [`docs/rules/ingestion_rules.md`](docs/rules/ingestion_rules.md) |
| Read the full functional spec | [`docs/specs/00_scoping.md`](docs/specs/00_scoping.md) |
| Know what each config file decides | [`config/README.md`](config/README.md) |
| Put the firm's logo and slide template in | [`config/brand/README.md`](config/brand/README.md) |
| Rules for an AI that edits the code (Claude Code, Copilot) | [`CLAUDE.md`](CLAUDE.md) |

## Start (one command)
macOS / Linux, in the VS Code terminal at the project root (or double-click `start.command` in Finder):
```bash
./start.sh
```
It activates (or creates) the conda environment `footprint` (Python 3.12) — or a local `.venv` when conda is not
installed —, checks that the port is free, installs the packages, generates the fictional demo data if the data
folder is empty, and opens the dashboard at http://127.0.0.1:8000. Keep the window open; Ctrl+C stops it.
Options: `--update` (fetch the latest code first, `git pull --ff-only`), `--port 8001`.
Windows: `start.bat` (same steps and options — not yet tested on Windows).

**Client data never goes to Git.** The data folder is `data/` by default (ignored by Git) or any folder you choose,
e.g. a OneDrive folder shared by the team: set `FOOTPRINT_DATA_DIR` or `data_dir:` in `config/project.yaml`
(`python -m backend.paths` shows the folder used). New or changed files are ingested automatically.

## Dashboard — the menu follows the engagement
1. **Project & Data** — Import (templates, drag and drop client files), Data quality (validation log), Data
2. **Center of Gravity** — ideal footprint from demand and the benchmark database
3. **Baseline** — today's network, costs, map and flows; approve a baseline snapshot
4. **Constraints & assumptions** — the rules the optimisation must respect, and the cost assumptions
5. **Optimisation** — preset, objective, closure rules, optional DC / greenfield layers; run time shown
6. **Scenarios & results** — savings (cash view), map, projects, utilisation, flows, sensitivity, library, PowerPoint pack

Option: **Greenfield focus** — where exactly in a region, on non-financial criteria.
Every table and chart exports to Excel (⤓ Excel). The bell lists new files, data updates and finished runs.
API documentation: http://127.0.0.1:8000/docs. To change the dashboard's code (Node.js 20+):
`python -m backend.api.run` in one terminal, `cd frontend && npm run dev` in another (http://localhost:5173).

## Commands (what the buttons run)
```bash
python -m demo_data_generator.messy           # round 1: fictional client files (data/raw 01–07, data/templates)
python -m demo_data_generator.client_answers  # round 2: the client's answers to the validation log (data/raw/08)
python -m backend.ingestion.run               # → data/consolidated/consolidated.xlsx (deliveries: config/project.yaml)
python -m backend.ingestion.template          # blank data-collection template from the data contract → data/templates/
python -m backend.quality.run                 # + VALIDATION_LOG, QA sheets, qa_report.json
python -m backend.model.run                   # → data/model/model_review.xlsx (READINESS)
python -m backend.optimization.run --all      # scenarios now / opti / bold with alternatives (≈ 11 min) → data/scenarios/<name>-<date-time>/ (never overwritten)
python -m backend.optimization.run --scenario opti --settings '{"optimise_dc": true, "objective": "recurring_only"}'
python -m backend.model.constraints_template --template data/templates/constraints_template.xlsx   # client workshop
python -m backend.optimization.sensitivity --scenario opti   # one assumption changed at a time (config/sensitivities.yaml)
python -m backend.optimization.check --scenario bold         # runs a scenario twice: IDENTICAL or DIFFERENT
python -m backend.reporting.deck              # PowerPoint pack of every scenario → data/reports/
python -m demo_data_generator.benchmarks      # fictional benchmark database → data/benchmarks/benchmarks.xlsx
python -m backend.location.benchmarks --template   # empty benchmark template → data/templates/benchmarks_template.xlsx
python -m backend.location.benchmarks --check      # import + validate the benchmark workbook (findings)
python -m backend.location.run                # Center of Gravity, number of sites free → data/center_of_gravity/<run>/
python -m backend.location.run --n-sites 6 --transport-only   # classic demand-weighted CoG (sanity check)
python -m pytest                              # ≈ 110 tests (≈ 5 min)
```

## Code checks
`pip install -r requirements-dev.txt`, then `ruff check && mypy && python -m pytest`. The same three checks run on
GitHub for every pull request (`.github/workflows/ci.yml`).
Round-1 view only (before the client's answers): `python -m backend.ingestion.run --exclude-delivery round2`.
The optimisation refuses to run while READINESS = NO; `--allow-not-ready` is for demos only (results stamped
NOT VALIDATED DATA). Guided tour: notebooks `01` → `04`. How it all works: `docs/guide/how_the_tool_works.md`.

## What to validate
Open the consolidated Excel, sheet **VALIDATION_LOG**: every missing value, assumption, conflict and
unrecognised label, with an owner (client / consultant) and a status to set (to_validate → validated / rejected).
Your decisions are kept in `config/validation_decisions.csv` and re-applied at every run, so you can change them later.

## Business rules and costs
- Constraints: `config/constraints.yaml` (only `status: validated` ones are applied).
- Cost model rules: `config/cost_model.yaml`; completion assumptions: `config/assumptions.yaml`.
- Review: `data/model/model_review.xlsx` — READINESS says whether the optimisation may run.
- Optimisation settings (MIP gap, node budget, time limit): `config/optimisation.yaml`; scenarios:
  `config/scenarios.yaml`; sensitivity cases: `config/sensitivities.yaml`.
- Results: `data/scenarios/<run_id>/results.xlsx` — SUMMARY, SAVINGS_BY_LEVER, SITES, LINES, ALLOCATION, FLOWS.
  Every run keeps its own folder (`run_id` = scenario + date-time, `meta.json` with parent run, data fingerprint and
  approved baseline). The **Scenario library** page lists them: open, rerun as a linked run, archive, download, and
  compare several runs in one workbook (`python -m backend.reporting.compare [run ids]`).
- Center of Gravity: settings `config/center_of_gravity.yaml`, benchmark checks `config/benchmarks.yaml`;
  results `data/center_of_gravity/<run>/results.xlsx` — SUMMARY, COSTS, SITES, ASSIGNMENT, CANDIDATES, SOURCES.

## Layout
| Folder | Content |
|---|---|
| `config/` | Everything that changes from one client to another: `mapping.yaml` (which file → which table), `site_aliases.csv` (site correspondence table), `assumptions.yaml`, `quality.yaml`, vocabulary and country master |
| `backend/model/schemas.py` | The data contract: the tables of the consolidated Excel |
| `backend/ingestion/` | Reading, normalisation, merging of sources, traceability |
| `backend/quality/` | Quality checks, validation log and decisions |
| `backend/model/constraints.py`, `costs.py` | Constraint register compiler; cost model (fixed-cost absorption) |
| `backend/optimization/` | The MILP (Pyomo + HiGHS), baseline check, scenarios, near-optimal alternatives, sensitivity, reproducibility check |
| `backend/location/` | Benchmark database (template, import, checks), Center of Gravity, greenfield candidates, Greenfield focus scoring |
| `backend/reporting/` | PowerPoint pack (firm template when present), Excel look, scenario comparison |
| `backend/chatbot/` | Optional AI assistant (constraints, ingestion suggestions) — proposes only, never applies |
| `backend/api/` | FastAPI for the dashboard (reads the pipeline outputs; writes decisions and the register; launches runs) |
| `frontend/` | React + Vite + TypeScript dashboard (map: react-leaflet, charts: recharts) |
| `demo_data_generator/` | Fictional data generation ("truth", a "messy" round 1, then the client's round-2 answers) |
| `data/` | **Local only, ignored by Git** — client files, consolidated Excel, model review, scenario results, packs (see `data/README.md`) |
| `start.sh`, `start.command`, `start.bat` | One-command start (macOS / Linux, Finder double-click, Windows) |
| `notebooks/` | Step-by-step walkthroughs (the code stays in `backend/`) |
| `tests/` | Automated tests |
| `docs/` | `guide/` (how to use), `rules/` (ingestion rules), `specs/` (functional spec) — see "Start here" |
| `tools/` | `export_clean_copy.sh` — clean zip of the code for a new client / the corporate repo |
