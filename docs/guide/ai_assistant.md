# AI assistant — describe a rule in plain words (optional)

Constraints page → panel **Describe a rule (AI assistant)**. You write a business rule in plain words; the tool
proposes a structured constraint (type, scope, value / share), restates it in one sentence, gives a confidence,
asks questions when the rule is ambiguous and previews its effect on the current data. You then click
**Add as proposed** (or **Edit in the form** to adjust it first).

The tool works fully without it: it is **off by default** (`LLM_ENABLED=false`) and the page then shows one line.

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

- the rule text you typed;
- the list of supported constraint types and their fields;
- ids and labels of the consolidated data: bottling sites and distilleries (id, name, country, region, zone),
  products (id, brand, quality, category), regions, zones, categories, qualities, liquid types, origin tags.

**Never sent**: costs, volumes, capacities, demand, results. The preview is computed locally.

## Cost (order of magnitude)

One translation ≈ 6–8 k input tokens (the id lists) + < 0.5 k output tokens, ×2 when the answer is retried.
With a small model (e.g. `claude-haiku-4-5`) that is about **one cent per rule**; a workshop of 50 rules costs
well under one euro. Check the provider's current price list; the gateway's own pricing applies on the corporate
set-up.
