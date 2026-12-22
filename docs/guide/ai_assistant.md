# AI assistant (optional)

Two uses, both **proposals only** — a human accepts or rejects every output, and the optimisation stays
deterministic:

1. **Constraints** — describe a rule in plain words (below).
2. **Ingestion** (rule A22, validated 2026-12-22) — mapping suggestions for a new client
   file, matching of unrecognised labels, gap-bridging hypotheses for missing values (section
   [Ingestion suggestions](#ingestion-suggestions)).
3. **Benchmark and greenfield-focus data in any format** (rule A23, validated 2026-12-22) —
   column mapping of a benchmark extract or a public statistics file (section
   [Import another format](#import-another-format-benchmarks-and-greenfield-focus)).

## Constraints — describe a rule in plain words

Constraints page → panel **Describe a rule (AI assistant)**. You write a business rule in plain words; the tool
proposes a structured constraint (type, scope, value / share), restates it in one sentence, gives a confidence,
asks questions when the rule is ambiguous and previews its effect on the current data. You then click
**Add as proposed** (or **Edit in the form** to adjust it first).

The tool works fully without it: it is **off by default** (`LLM_ENABLED=false`) and the page then shows one line.

## Hypotheses, never data filled on its own (rules A22, A23)

The assistant may **propose** a number that is not in the files — a hypothesis for a missing value, a numeric
constant, a conversion factor (e.g. ×1.07 for USD → EUR) — but each one comes with its logic, is shown apart as a
**hypothesis** and must be **confirmed one by one** by the consultant: Accept stays disabled until every hypothesis
is ticked, and the confirmed hypotheses are written in the comment of the accepted block. It never fills a database
by itself: gap estimates are computed by the tool from the client data or the team's benchmark database (the
assistant picks the method and the comparable rows), and plain unit factors (×1000 for kEUR…, list
`mapping.allowed_factors`) are not hypotheses.

## What it does / does not do

| Does | Does not |
|---|---|
| Translates one rule into one of the supported types (`backend/model/constraints.py`) | Validate, apply or save anything by itself |
| Resolves words to the ids of the data ("the French sites" → `{country: FR}`) | Invent ids: every scope value is checked against the consolidated data |
| Checks its answer with the same model as the register; an invalid answer is sent back once with the errors | Retry endlessly: a second invalid answer is shown as an error |
| Flags a rule no type can express as `custom` (shown as NOT SUPPORTED, never applied) | Extend the model: a `custom` rule needs a backend change |
| Previews the effect (products / sites in scope, pairs forbidden, checks) with the model-review compiler | Run the optimisation |

**Add as proposed** goes through the normal `POST /api/constraints`: the rule is created with status `proposed`
(source "AI assistant"). Only a human changing its status to `validated` in the register makes the solver use it.

API: `GET /api/assistant/status` → `{enabled, provider, model, message}` (never the key);
`POST /api/assistant/propose-constraint {text}` → the proposal and its preview (503 when the assistant is off).
Code: `backend/chatbot/` (config, provider-agnostic HTTPS client, translator) and `backend/api/routes_assistant.py`.

## Ingestion suggestions

Every output is shown with the badge **AI suggestion — to validate**, apart from the deterministic values, and is
checked server-side. **Nothing is written before you click Accept** (your name is required and recorded).
Settings (sample size, allow-list of estimate methods, drivers, benchmark fields): `config/ai_assistant.yaml`.
Code: `backend/chatbot/mapping_assist.py`, `label_assist.py`, `estimate_assist.py`; writers
`backend/ingestion/config_writers.py`.

| Feature | Where | The assistant proposes | Checked by the tool | Accept writes |
|---|---|---|---|---|
| Mapping | Project & Data → client files → **Suggest mapping** next to a file not used by the mapping | sheet → table, column → field, unit / kEUR conversion, total rows to drop, confidence, unmapped columns with reasons, questions | data contract (`backend/model/schemas.py`), the file's real headers (header row found by the tool), rule syntax of `mapping.yaml`, key fields mapped; an invalid answer is sent back once, then an error | a YAML block appended to `config/mapping.yaml` with `# proposed by AI assistant, accepted by <author> on <date>`. Then run the data pipeline |
| Label matching | Data quality → `unrecognised_label` items → **Suggest matches** (selected items) or the item's editor | per label: site id / vocabulary value / ISO2 code, confidence, one-line reason — or *no match* | the target must be in the site master (of the expected site type), the vocabulary or `countries.csv`; an unknown target is sent back once, then rejected | `config/site_aliases.csv` (comment `ai_suggested: accepted by …`), a variant in `config/reference/vocabulary.yaml` (comment line `# ai_suggested: …`) or a `country_aliases` entry. Then run the data pipeline |
| Estimate | Data quality → `missing_data` item (a missing numeric value of an existing row) → **Suggest an estimate** | a method of the allow-list (`peer_median`, `peer_mean`, `ratio_to_peers`, `benchmark_value`), the peer rows, the driver, a rationale, a confidence, the question to ask the client | the method, the peers (same table, same site type, with a value) and the driver; **the value is computed by the tool** from the consolidated data — any number in the answer is ignored | a consultant correction (rule A21) with reason `AI-assisted estimate: <method> — <rationale> \| <formula> \| to confirm with the client: <question>`. After the next pipeline run it is listed in VALIDATION_LOG as an **ESTIMATE** (warning, owner client, to validate) |

Not supported (the assistant says so): product codes and units that cannot be read, a missing *row* (e.g. a dry
goods cost for a region — a correction never creates a row), a value given in another raw file (ask the client or
add the file to the mapping).

API: `POST /api/assistant/suggest-mapping {file}`, `accept-mapping {file, sources, author}`,
`suggest-labels {item_ids}`, `accept-label {item_id, target, author, reason}`, `suggest-estimate {item_id}`,
`accept-estimate {item_id, method, peers, driver, rationale, question, author}`. The suggest endpoints answer 503
when the assistant is off; the accept endpoints re-check everything (the estimate is recomputed).

## Import another format (benchmarks and greenfield focus)

Where: **Center of Gravity → Benchmark database → Import another format (AI)** (target: the benchmark workbook) and
**Greenfield focus → Import another format (AI)** (target: the values of the selected study). Drop any `.xlsx` /
`.csv`; it waits in `<data>/imports/<upload_id>/` until you accept.

1. If a **saved recipe** fits the file (same sheets and headers), *Apply saved recipe* previews the import **without
   the assistant** (works with `LLM_ENABLED=false`).
2. Otherwise *Suggest mapping (AI)*: the assistant proposes, for each sheet, the target table (benchmarks) or
   criterion ids (study), the key column (country, region, location, candidate…), a unit conversion of the allow-list
   (`config/ai_assistant.yaml` → `import.units`), the currency of money fields, unmapped columns with reasons and
   questions. The tool checks it against the schema and the real headers and checks the key resolves (one retry,
   then an error).
3. The **preview** lists every cell that would be written — values read from the file and converted **by the tool**:
   *new row*, *fills an empty cell*, *same value*, *conflict* (tick *overwrite* per cell, or *Tick all*), *other
   currency* (never written). Rows whose key does not resolve are listed, not imported.
4. **Accept** (your name; for benchmarks also the confidence of new rows; optionally a recipe name): the benchmark
   workbook is copied to `benchmarks_<timestamp>.xlsx` first, every value gets
   `source = <file> (AI-assisted import, accepted by <you> <date>)`, the benchmark checks run and their findings are
   shown; the recipe is saved in `config/import_recipes/<name>.yaml`. An event appears under the bell.

API: `POST /api/import-assist/upload` (multipart file, target, study_id), `suggest`, `preview` (mapping or recipe),
`accept {upload_id, target, study_id, mapping, author, overwrite, confidence, recipe_name}`, `GET recipes`.
Code: `backend/chatbot/import_assist.py`, `backend/api/routes_import_assist.py`.

## Set-up with a personal key (tests, fictional data only)

1. Copy `.env.example` to `.env` at the repo root (`.env` is git-ignored and refused by `tools/export_clean_copy.sh`).
2. Fill in:
   ```
   LLM_ENABLED=true
   LLM_PROVIDER=anthropic
   LLM_API_KEY=<your key>
   LLM_MODEL=claude-haiku-4-5
   ```
3. Reload the Constraints page (no restart needed: settings are read at each call).

Use a personal key **only with the fictional demo data**. Real client data goes through the corporate gateway.

## Switching to the corporate gateway

Change `.env` only — no code change:

```
LLM_ENABLED=true
LLM_PROVIDER=azure_openai          # or openai_compatible for a generic gateway, openai, anthropic
LLM_BASE_URL=https://<gateway host>   # endpoint root given by IT
LLM_API_KEY=<gateway key>
LLM_MODEL=<deployment or model name>
LLM_API_VERSION=2024-06-01         # azure_openai only
LLM_TIMEOUT_S=60
```

| Provider | Request sent |
|---|---|
| `anthropic` | `POST {LLM_BASE_URL or https://api.anthropic.com}/v1/messages`, header `x-api-key` |
| `openai` | `POST {LLM_BASE_URL or https://api.openai.com/v1}/chat/completions`, `Authorization: Bearer` |
| `azure_openai` | `POST {LLM_BASE_URL}/openai/deployments/{LLM_MODEL}/chat/completions?api-version=…`, header `api-key` |
| `openai_compatible` | `POST {LLM_BASE_URL}/chat/completions`, `Authorization: Bearer` |

Plain HTTPS (`httpx`), so the machine's proxy settings (`HTTPS_PROXY`) apply. The status line on the page tells
what is missing (key, model, base URL).

## Data sent to the provider

> **Mapping suggestions and estimates send data VALUES** (sample rows of the file; peer rows with the value of the
> missing field). With a personal API key use **only the fictional demo data**. Real client data requires the
> **corporate-approved gateway** (section above) — never a personal key.

**Import another format** (benchmarks, greenfield focus): the file name, sheet names, column headers and
`import.sample_rows` (default 5) data rows per sheet, each truncated to `import.max_cell_chars` (default 40)
characters — so **data values are sent**; plus the target schema (benchmark tables and fields, or the study's
criteria with units / directions and its candidates: id, name, country, region) and the unit allow-list. The full
file is read locally; the values written are never taken from the answer. With a personal key use **fictional data
only**; real benchmark extracts or client-related files go through the **corporate gateway**.

**Constraints** (Describe a rule):

- the rule text you typed;
- the list of supported constraint types and their fields;
- ids and labels of the consolidated data: bottling sites and distilleries (id, name, country, region, zone),
  products (id, brand, quality, category), regions, zones, categories, qualities, liquid types, origin tags.

**Never sent**: costs, volumes, capacities, demand, results. The preview is computed locally.

**Mapping suggestion**: the file name, sheet names, the column headers and `mapping.sample_rows` (default 5) data
rows per sheet, each value truncated to `mapping.max_cell_chars` (default 40) characters — at most 12 sheets and
60 columns; plus the data contract (tables, fields, types) and two existing mapping entries as examples.

**Label matching**: the labels, their kind, the table and file / cell reference where they were found; the
candidate lists: sites of the expected type (id, name, city, country, type), the canonical values of the vocabulary
and their variants, or the country master (ISO2, names). No cost, volume or capacity.

**Estimate**: the target row (key and text fields: name, city, country, region, site type…), up to
`estimates.max_peers_sent` (default 40) candidate peer rows of the same table with their **value of the missing
field** and their drivers (line capacity, baseline volume of a site; capacity of a line), and the allowed methods.
The benchmark value, when chosen, is read locally — benchmarks are not sent.

## Cost (order of magnitude)

Ingestion: a mapping suggestion ≈ 3–5 k input tokens and ≤ 3 k output tokens; a batch of label matches ≈ 2–8 k
input tokens (the candidate lists); an estimate ≈ 2–4 k input tokens. A few cents at most per suggestion with a
small model.

One translation ≈ 6–8 k input tokens (the id lists) + < 0.5 k output tokens, ×2 when the answer is retried.
With a small model (e.g. `claude-haiku-4-5`) that is about **one cent per rule**; a workshop of 50 rules costs
well under one euro. Check the provider's current price list; the gateway's own pricing applies on the corporate
set-up.
