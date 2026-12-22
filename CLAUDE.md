# CLAUDE.md — project rules for manufacturing-footprint-redesign-tool

This file is for the AI that writes code (Claude Code, GitHub Copilot). Read it before any change.

## Context
Manufacturing footprint redesign tool (spirits bottling). Pipeline:
ingestion → quality control + validation log → constraints and assumptions → optimisation (Pyomo + HiGHS) → dashboard (FastAPI + React).
The reference spec is `docs/specs/00_scoping.md`. When in doubt, it prevails.

## Non-negotiable rules
1. **Fictional data only.** Never add a client name, a real brand or a real site.
2. **Ingestion rules.** Before touching `backend/ingestion/` or `config/`, read `docs/rules/ingestion_rules.md` and follow it. When a situation is not covered, do **not** decide: flag it in VALIDATION_LOG and ask.
3. **No silent completion.** Never fill, guess or correct a value without (a) a rule in `config/` and (b) a trace in `_lineage` / `_issues` that ends up in VALIDATION_LOG.
4. **Contracts between modules.** Every module reads and writes the schemas defined in `backend/model/schemas.py`. A schema never changes without updating the spec and the tests.
5. **Traceability.** Every value of the consolidated Excel carries `source` and `comment`, and its origin is in `_lineage`.
6. **Constraints.** The solver only reads constraints with `status: validated` in `config/constraints.yaml`. The chatbot can only *propose* (`status: proposed`).
7. **Configuration over code.** Mappings, aliases, assumptions and parameters live in `config/`, never hard-coded.
8. **Optional chatbot.** The tool must work without an LLM API key (`LLM_ENABLED=false`).
   **The runtime AI never fills data on its own** (rules A22, A23): it proposes mappings, matches and hypotheses; a
   number that is not in a file is a hypothesis with its logic, confirmed one by one by the consultant; nothing is
   written before the consultant accepts it.
9. **Tests.** Each phase adds its tests in `tests/`. `pytest` must pass before any commit.
10. **Language.** Everything in the repo is in English: code, comments, docstrings, docs, config, sheet and column names.

## Stack
- Python 3.11+: pandas, pydantic, pandera, pyomo, highspy, fastapi, openpyxl.
- Frontend: React + Vite + TypeScript, with a map (deck.gl or react-leaflet).
- Solver: HiGHS (open source).

## Conventions
- Identifiers: `BTL_xxx` (bottling), `DST_xxx` (distillery), `DC_xxx`, `PRD_xxxx`, `MKT_<ISO2>`.
- Units: bottles, litres, euros, km. Conversions of client data happen **only** in `backend/ingestion/`; the generic
  benchmark database converts its currencies in its own import (`backend/location/benchmarks.py`, validated 2026-12-22);
  the AI-assisted imports of benchmark and Greenfield focus data convert units in `backend/chatbot/import_assist.py`
  (rule A23, validated 2026-12-22).
- Liquid types: `clear`, `aged`. Severities: `blocking`, `warning`, `info`.
- Notebooks (`notebooks/`) only demonstrate: they call code from `backend/`, they never contain logic.
