"""Optional AI assistant (P6): plain words → a constraint proposal. Off by default (LLM_ENABLED=false).

- `config`: settings from the environment / `.env` (provider, model, key, base URL).
- `client`: provider-agnostic HTTPS call (anthropic, openai, azure_openai, openai_compatible).
- `translator`: prompt, strict JSON parsing, validation against the register model and the data, preview.

It only PROPOSES: nothing here writes to config/constraints.yaml.
"""
