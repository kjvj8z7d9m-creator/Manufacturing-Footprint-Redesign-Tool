# Data ingestion rules

> **Owner: tool lead.** This document defines what the AI (Claude, Copilot) is and is not allowed to do
> when it ingests and transforms client data. It overrides any default behaviour.
>
> - Section A describes what the engine does **today**, so you can amend or reject it.
> - Section B is yours to write: one rule per line, with an ID.
> - **When a situation is not covered by a rule, the AI must not decide: it flags the case in
>   VALIDATION_LOG and asks.**

---

## A. Current behaviour of the engine

> **Status: validated by the tool lead on 2026-10-20.** Any change to these behaviours must be agreed and recorded here.

| ID | Situation | What the engine does today | Flagged in |
|---|---|---|---|
| A01 | Same value given by client file and template | Client file wins (priority `client_raw > template > assumption`, per table in `config/mapping.yaml`) | `_conflicts`, VALIDATION_LOG if values differ by > 0.5 % |
| A02 | Value missing in every source | Left empty, unless a rule of `config/assumptions.yaml` applies | VALIDATION_LOG (missing_data or assumption) |
| A03 | Volume in 9 L cases or hl | Converted into bottles with the product's average bottle size | — |
| A04 | Bottle size unknown for that conversion | 0.75 L used | VALIDATION_LOG (assumption) |
| A05 | Cost entered as negative | Absolute value used | VALIDATION_LOG (for_information) |
| A06 | Cost in kEUR | × 1000 (declared per sheet or per column in the mapping) | — |
| A07 | Total / subtotal rows | Removed | VALIDATION_LOG (for_information) |
| A08 | Strictly identical duplicate rows | Second one removed | VALIDATION_LOG (for_information) |
| A09 | Same key on several rows in transactional tables (e.g. sales + returns) | Summed | — |
| A10 | Site label in free text | Matched to the site master by city name after removing generic words | VALIDATION_LOG if not matched |
| A11 | Site label that cannot be matched (internal code…) | Not guessed; resolved only through `config/site_aliases.csv` | VALIDATION_LOG (unrecognised_label) |
| A12 | Country as ISO2 / ISO3 / English / French name | Matched to the country master | VALIDATION_LOG if not matched |
| A13 | Category / quality / liquid type spelled differently | Matched through `config/reference/vocabulary.yaml` only | VALIDATION_LOG if not in the vocabulary |
| A14 | Line capacity given as speed × hours | Annual capacity = speed × hours | VALIDATION_LOG (for_information) |
| A15 | Product used in volumes but absent from the product master | Kept in volumes, not invented in the master | VALIDATION_LOG (missing_data, blocking) |
| A16 | `complexity_coef` absent | Quality factor (1.00 / 1.15 / 1.30) × maturation factor (clear 1.00 / aged 1.10) — `config/assumptions.yaml`; left empty if quality or liquid type is unknown | VALIDATION_LOG (assumption) |
| A17 | `liquid_type` absent | Derived from category for Whisky and Cognac (aged), Vodka and Gin (clear) only | VALIDATION_LOG (assumption) |
| A18 | Liquid type written "gold" / "crystal" | Read as aged / clear (vocabulary) | — |
| A19 | Decisions typed in VALIDATION_LOG | Saved in `config/validation_decisions.csv` before the Excel is regenerated, re-applied at each run | QA_summary lists decisions whose item disappeared |
| A20 | Same field given by two client files (e.g. round-1 file and the client's round-2 answers) | Within the same source type, the source declared **first** in `config/mapping.yaml` wins; the round-2 answers are declared before the round-1 files. Added in P4, **validated by the tool lead on 2026-10-21**. | `_conflicts`, VALIDATION_LOG (conflict) if the values differ |
| A21 | Consultant corrects one consolidated value from the dashboard (Data page) | **Validated by the tool lead on 2026-12-22.** Stored in `config/manual_corrections.csv` (table, key, field, value, author, reason, timestamp; append-only, the last line for a cell wins). Applied at the next ingestion as the highest-priority source type `consultant_correction`, after the merge and before the assumptions; only on an existing row and a non-key field (never creates a row); parsed like the template. The value's `_lineage` entry is replaced by the correction (author, reason, timestamp, value replaced and its source). A correction that cannot be applied (unknown table / field / key, unreadable value, no author or reason) is not applied. Excluded deliveries (`config/project.yaml`) do not affect corrections. | VALIDATION_LOG (manual_correction, for_information, owner consultant); `_issues` + VALIDATION_LOG (correction_not_applied, warning) when not applied |
| A22 | AI assistant suggestions for ingestion (optional, `LLM_ENABLED`) | **Validated by the tool lead on 2026-12-22.** **No data filled on its own:** the assistant may PROPOSE a number that is not in the files — a hypothesis for a gap, a numeric constant, a conversion factor — but only with its logic, shown apart as a hypothesis, and each one is confirmed one by one by the consultant (Accept is refused while one is unconfirmed). It never fills a database by itself: gap estimates are computed by the tool from the client data or the team's benchmark database (method + peers chosen by the assistant), plain unit factors (`mapping.allowed_factors`: 1000, 0.001…) need no hypothesis, and anything else needs a clear logic (`why`). The assistant only PROPOSES; nothing is written until the consultant clicks **Accept** (name required), and the optimisation stays deterministic. (1) *Mapping* of a raw file not described in `config/mapping.yaml`: sheet → table, column → field with unit / kEUR conversions, checked against the data contract and the real headers of the file (one retry, then an error); Accept appends a YAML block to `config/mapping.yaml` with the comment `# proposed by AI assistant, accepted by <author> on <date>`; the consultant then reruns the ingestion. A volume in cases / hl without a unit column is never converted with a guessed factor. (2) *Unrecognised labels* (A10–A13): best site id / vocabulary value / ISO2 code with a confidence and a reason, or "no match"; a target not in the reference data is rejected. Accept writes `config/site_aliases.csv` (comment `ai_suggested: accepted by …`), a variant of `config/reference/vocabulary.yaml` (comment line `# ai_suggested: …`) or a `country_aliases` entry of the vocabulary (an alias never overrides the country master). (3) *Missing non-key numeric values* (costs, capacities…): the assistant picks a method of the allow-list of `config/ai_assistant.yaml` (peer_median, peer_mean, ratio_to_peers, benchmark_value) and the peer rows, and writes the rationale and the question to the client; the **value is computed by the tool** from the consolidated data (any value in the answer is ignored). A missing row is never estimated. Accept records a consultant correction (A21) whose reason starts with `AI-assisted estimate: <method> — <rationale>`, author = the consultant. | Mapping / labels: nothing until accepted, then read like any configuration. Estimates: `_lineage` (consultant_correction) and VALIDATION_LOG (manual_correction, **warning**, owner **client**, to_validate, description "ESTIMATE (AI-assisted, to confirm with the client)") |
| A23 | AI-assisted import of benchmark and greenfield-focus data in any format (optional, `LLM_ENABLED`) | **Validated by the tool lead on 2026-12-22.** Same "no invented data" principle as A22: every value comes from the uploaded file. For files that are not our templates (benchmark extracts, public statistics: employment by region, labour availability, logistics, energy…) uploaded on the Center of Gravity page (target: benchmark workbook) or the Greenfield focus page (target: the values of one study). The tool finds the header row of each sheet and sends sheet names, headers, ≤ 5 truncated sample rows per sheet and the target schema (benchmark tables / fields, or the study's criterion ids, units, directions and candidates). The assistant proposes a MAPPING only: source sheet / column → target table / field or criterion id, a unit conversion of the allow-list of `config/ai_assistant.yaml` (`import.units`: thousand_to_unit, percent_to_share, per_month_to_per_year…), the key used to join the rows (country, region, location, flow type / archetype, or candidate / region / country of a study), the currency (column, or constant read from a header), unmapped columns with reasons, questions. The server checks it against the schema and the real headers, checks the units are in the allow-list, that a money field has a currency and that the key resolves on the file (one retry, then an error). **Values are read and converted by the tool** (numbers in the answer are ignored); keys are resolved by the tool (country master + `country_aliases`, regions of `countries.csv`, candidate names / regions); unresolved rows are listed and not imported. Currencies are not converted here: the row keeps its currency and the benchmark import converts it (fx_to_eur). The preview shows each cell as new row / fills an empty cell / same / conflict / other currency. **Accept** (name required) writes new rows and empty cells only; an existing different value is overwritten only when the consultant ticks that cell; a value in another currency than its row is never written. Benchmarks: the workbook is copied to `benchmarks_<timestamp>.xlsx` first, `source` = `<file> (AI-assisted import, accepted by <author> <date>)` (appended to the existing source of a touched row, `comment` lists the fields), new rows get the confidence chosen at Accept, then the benchmark checks run. Greenfield focus: the study values get that source. The accepted mapping can be saved as a recipe `config/import_recipes/<name>.yaml`, offered ("Apply saved recipe") and applied **without the assistant** when a file with the same sheets and headers comes back. A filled benchmark TEMPLATE uploaded on the page replaces the workbook after validation (backup kept); blocking findings → not replaced unless the consultant confirms. | Benchmark findings (backend/location/benchmarks.py) shown after the import; notification `import_assist` / `benchmarks` in the activity feed; `source` of every value written |

---

## B. Rules (to be written by the tool lead)

Format: `R-xx | rule | why | how it must be flagged`

<!--
Examples of the kind of rules you may want to write:
R-01 | Never fill a missing cost with a median or an average | the client must provide it | VALIDATION_LOG, blocking
R-02 | A conflict above 10 % must be validated by the client, below 10 % by the consultant | … | …
R-03 | Never delete a client row; only exclude it with a reason | traceability | _issues
-->

| ID | Rule | Why | How it must be flagged |
|---|---|---|---|
| R-01 | | | |

---

## C. How these rules are enforced

- `CLAUDE.md` tells any AI working on the repo to read this file before touching `backend/ingestion/` or `config/`.
- Each rule in section B should end up either as configuration (`config/*.yaml`, `config/site_aliases.csv`) or as a test in `tests/` — a rule without a test is only a wish.
