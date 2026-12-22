"""Settings of the optional AI assistant, read from the environment (and a `.env` file at the repo root, if any).

The tool works without any of this: `LLM_ENABLED` is false by default. Variables already set in the environment
win over the `.env` file. The API key is never returned by the API nor written to a log.

    LLM_ENABLED      true | false (default false)
    LLM_PROVIDER     anthropic | openai | azure_openai | openai_compatible (default anthropic)
    LLM_API_KEY      the key (personal key for tests, or the corporate gateway's key)
    LLM_MODEL        model name (azure_openai: the deployment name); default per provider
    LLM_BASE_URL     endpoint root — required for azure_openai and openai_compatible (e.g. a corporate gateway)
    LLM_API_VERSION  azure_openai only (default 2024-06-01)
    LLM_TIMEOUT_S    request timeout in seconds (default 60)
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

PROVIDERS = ("anthropic", "openai", "azure_openai", "openai_compatible")
DEFAULT_MODELS = {"anthropic": "claude-haiku-4-5", "openai": "gpt-4o-mini", "azure_openai": "", "openai_compatible": ""}
KEYS = ("LLM_ENABLED", "LLM_PROVIDER", "LLM_API_KEY", "LLM_MODEL", "LLM_BASE_URL", "LLM_API_VERSION", "LLM_TIMEOUT_S")


@dataclass(frozen=True)
class LLMSettings:
    enabled: bool = False
    provider: str = "anthropic"
    api_key: str = ""
    model: str = ""
    base_url: str = ""
    api_version: str = "2024-06-01"
    timeout_s: float = 60.0

    def problem(self) -> str | None:
        """Why the assistant cannot be used with these settings (None when it can)."""
        if not self.enabled:
            return "AI assistant off — set LLM_ENABLED=true and an API key in .env (see docs/guide/ai_assistant.md)"
        if self.provider not in PROVIDERS:
            return f"LLM_PROVIDER must be one of {', '.join(PROVIDERS)} (got '{self.provider}')"
        if not self.api_key:
            return "LLM_API_KEY is empty (see docs/guide/ai_assistant.md)"
        if not self.model:
            return f"LLM_MODEL is required for provider {self.provider}"
        if self.provider in ("azure_openai", "openai_compatible") and not self.base_url:
            return f"LLM_BASE_URL is required for provider {self.provider}"
        return None

    def public(self) -> dict:
        """What the dashboard may see — never the key."""
        problem = self.problem()
        return dict(enabled=problem is None, provider=self.provider if self.enabled else None,
                    model=self.model if self.enabled else None, message=problem)


def read_dotenv(path: Path) -> dict[str, str]:
    """Minimal `.env` parser: KEY=value lines, `#` comments, optional quotes and `export ` prefix."""
    out: dict[str, str] = {}
    if not path.is_file():
        return out
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[len("export "):]
        key, _, val = line.partition("=")
        val = val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in "\"'":
            val = val[1:-1]
        elif " #" in val:
            val = val.split(" #", 1)[0].rstrip()
        out[key.strip()] = val
    return out


def load_settings(root: Path | str | None = None, environ: dict[str, str] | None = None) -> LLMSettings:
    env = dict(read_dotenv(Path(root) / ".env")) if root is not None else {}
    env.update({k: v for k, v in (os.environ if environ is None else environ).items() if k in KEYS})
    provider = (env.get("LLM_PROVIDER") or "anthropic").strip().lower()
    try:
        timeout = float(env.get("LLM_TIMEOUT_S") or 60)
    except ValueError:
        timeout = 60.0
    return LLMSettings(
        enabled=(env.get("LLM_ENABLED") or "false").strip().lower() in ("1", "true", "yes", "on"),
        provider=provider,
        api_key=(env.get("LLM_API_KEY") or "").strip(),
        model=(env.get("LLM_MODEL") or DEFAULT_MODELS.get(provider, "")).strip(),
        base_url=(env.get("LLM_BASE_URL") or "").strip().rstrip("/"),
        api_version=(env.get("LLM_API_VERSION") or "2024-06-01").strip(),
        timeout_s=timeout,
    )
