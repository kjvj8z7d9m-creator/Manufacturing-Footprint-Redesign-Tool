# Data ingestion rules

> **Owner: Andoni.** This document defines what the AI (Claude, Copilot) is and is not allowed to do
> when it ingests and transforms client data. It overrides any default behaviour.
>
> - Section A describes what the engine does **today**, so you can amend or reject it.
> - Section B is yours to write: one rule per line, with an ID.
> - **When a situation is not covered by a rule, the AI must not decide: it flags the case in
>   VALIDATION_LOG and asks.**

---

## A. Current behaviour of the engine (to review)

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
| A16 | `complexity_coef` absent | Set by quality (1.0 / 1.3 / 1.15) — `config/assumptions.yaml` | VALIDATION_LOG (assumption) |
| A17 | `liquid_type` absent | Derived from category for Whisky (aged), Vodka and Gin (clear) only | VALIDATION_LOG (assumption) |

---

## B. Rules (to be written by Andoni)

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
