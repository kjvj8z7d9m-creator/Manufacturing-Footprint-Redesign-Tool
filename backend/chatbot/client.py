"""Provider-agnostic LLM client over plain HTTPS (httpx), no vendor SDK.

Switching from a personal key to a corporate gateway is a configuration change only (`.env`):
provider + base URL + key. One function, `complete(settings, system, user_messages)`, returns the model's text.
"""
from __future__ import annotations

from typing import Any

import httpx

from .config import LLMSettings

ANTHROPIC_URL = "https://api.anthropic.com"
OPENAI_URL = "https://api.openai.com/v1"
MAX_TOKENS = 1024


class LLMError(RuntimeError):
    """The provider could not be reached or answered with an error (the message never contains the key)."""


def _http_post(url: str, headers: dict[str, str], body: dict, params: dict | None, timeout: float) -> dict:
    """The single network call (tests replace it)."""
    r = httpx.post(url, headers=headers, json=body, params=params, timeout=timeout)
    if r.status_code >= 400:
        raise LLMError(f"provider answered HTTP {r.status_code}: {r.text[:300]}")
    return r.json()


def build_request(s: LLMSettings, system: str, messages: list[dict[str, str]],
                  max_tokens: int = MAX_TOKENS) -> tuple[str, dict, dict, dict | None]:
    """(url, headers, body, query params) for the configured provider."""
    if s.provider == "anthropic":
        url = f"{s.base_url or ANTHROPIC_URL}/v1/messages"
        headers = {"x-api-key": s.api_key, "anthropic-version": "2023-06-01", "content-type": "application/json"}
        body: dict[str, Any] = dict(model=s.model, max_tokens=max_tokens, temperature=0, system=system,
                                    messages=messages)
        return url, headers, body, None
    chat = [{"role": "system", "content": system}, *messages]
    body = dict(model=s.model, max_tokens=max_tokens, temperature=0, messages=chat)
    if s.provider == "azure_openai":
        url = f"{s.base_url}/openai/deployments/{s.model}/chat/completions"
        return url, {"api-key": s.api_key, "content-type": "application/json"}, body, {"api-version": s.api_version}
    base = (s.base_url or OPENAI_URL) if s.provider == "openai" else s.base_url
    return f"{base}/chat/completions", {"Authorization": f"Bearer {s.api_key}",
                                        "content-type": "application/json"}, body, None


def extract_text(provider: str, payload: dict) -> str:
    try:
        if provider == "anthropic":
            return "".join(b.get("text", "") for b in payload["content"] if b.get("type", "text") == "text")
        return payload["choices"][0]["message"]["content"] or ""
    except (KeyError, IndexError, TypeError) as e:
        raise LLMError(f"unexpected answer format from {provider}") from e


def complete(s: LLMSettings, system: str, messages: list[dict[str, str]], max_tokens: int = MAX_TOKENS) -> str:
    url, headers, body, params = build_request(s, system, messages, max_tokens)
    try:
        payload = _http_post(url, headers, body, params, s.timeout_s)
    except httpx.HTTPError as e:
        raise LLMError(f"could not reach the LLM provider ({type(e).__name__})") from e
    return extract_text(s.provider, payload)
