"""P6 tests: optional AI assistant (plain words → constraint proposal). No network: the HTTP call is mocked.

The API runs on a temporary copy of config/ and data/consolidated so the register of the repo is never touched.
"""
from __future__ import annotations

import json
import shutil

import pytest
from fastapi.testclient import TestClient

from backend.api.app import create_app
from backend.chatbot import client as llm
from backend.chatbot.config import KEYS, load_settings, read_dotenv
from tests._truth import ROOT

FAKE_KEY = "sk-test-not-a-real-key-123"


@pytest.fixture()
def env(tmp_path, monkeypatch):
    for k in KEYS:
        monkeypatch.delenv(k, raising=False)
    shutil.copytree(ROOT / "config", tmp_path / "config")
    if (ROOT / "data" / "03_consolidated").exists():
        shutil.copytree(ROOT / "data" / "03_consolidated", tmp_path / "data" / "03_consolidated")
    return tmp_path, TestClient(create_app(tmp_path))


def _enable(root, provider="anthropic", extra=""):
    (root / ".env").write_text(f"LLM_ENABLED=true\nLLM_PROVIDER={provider}\nLLM_API_KEY='{FAKE_KEY}'\n{extra}",
                               encoding="utf-8")


def _answers(monkeypatch, *texts, provider="anthropic"):
    """Each call to the provider returns the next text; the requests are recorded."""
    calls: list[dict] = []
    queue = list(texts)

    def fake(url, headers, body, params, timeout):
        calls.append(dict(url=url, headers=headers, body=body, params=params))
        text = queue.pop(0)
        if provider == "anthropic":
            return {"content": [{"type": "text", "text": text}]}
        return {"choices": [{"message": {"content": text}}]}

    monkeypatch.setattr(llm, "_http_post", fake)
    return calls


def _register_text(root) -> str:
    return (root / "config" / "constraints.yaml").read_text(encoding="utf-8")


FR_LOCK = dict(type="site_lock_open", description="French sites stay open", scope={"country": "FR"},
               confidence=0.9, interpretation="No bottling site in France may be closed.", questions=[],
               supported=True)


def test_disabled_by_default_returns_503(env):
    root, c = env
    st = c.get("/api/assistant/status").json()
    assert st["enabled"] is False and "LLM_ENABLED" in st["message"]
    r = c.post("/api/assistant/propose-constraint", json={"text": "French sites stay open"})
    assert r.status_code == 503 and "LLM_ENABLED" in r.json()["detail"]


def test_status_never_returns_the_key(env):
    root, c = env
    _enable(root)
    r = c.get("/api/assistant/status")
    st = r.json()
    assert st == dict(enabled=True, provider="anthropic", model="claude-haiku-4-5", message=None)
    assert FAKE_KEY not in r.text


def test_valid_proposal_is_returned_with_a_preview_and_nothing_saved(env, monkeypatch):
    root, c = env
    _enable(root)
    before = _register_text(root)
    calls = _answers(monkeypatch, "```json\n" + json.dumps(FR_LOCK) + "\n```")
    r = c.post("/api/assistant/propose-constraint", json={"text": "The French sites cannot be closed"})
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["proposal"] == {"type": "site_lock_open", "description": "French sites stay open",
                               "scope": {"country": "FR"}}
    assert out["supported"] is True and out["confidence"] == 0.9 and out["attempts"] == 1
    assert out["preview"]["sites_in_scope"] == 3
    assert _register_text(root) == before            # the assistant never writes to the register
    # the request: anthropic messages API, key in the header only, ids of the data in the prompt, no costs
    req = calls[0]
    assert req["url"].endswith("/v1/messages") and req["headers"]["x-api-key"] == FAKE_KEY
    assert "BTL_009" in req["body"]["system"] and "fixed_cost" not in req["body"]["system"]
    assert FAKE_KEY not in r.text
    # saving goes through the existing endpoint, always as proposed
    saved = c.post("/api/constraints", json={**out["proposal"], "author": "AI assistant"}).json()
    assert saved["status"] == "proposed" and saved["scope"] == {"country": "FR"}


def test_invalid_json_is_retried_once_then_an_error(env, monkeypatch):
    root, c = env
    _enable(root)
    calls = _answers(monkeypatch, "Sure! Here is the rule.", "{not json")
    r = c.post("/api/assistant/propose-constraint", json={"text": "French sites stay open"})
    assert r.status_code == 422 and "could not produce" in r.json()["detail"]
    assert len(calls) == 2
    retry = calls[1]["body"]["messages"]
    assert retry[-1]["role"] == "user" and "invalid" in retry[-1]["content"]


def test_retry_fixes_the_answer(env, monkeypatch):
    root, c = env
    _enable(root)
    _answers(monkeypatch, json.dumps(dict(FR_LOCK, type="min_site_volume")),   # min_share missing
             json.dumps(dict(FR_LOCK, type="min_site_volume", min_share=0.5)))
    out = c.post("/api/assistant/propose-constraint", json={"text": "French sites keep half their volume"}).json()
    assert out["attempts"] == 2 and out["proposal"]["min_share"] == 0.5


def test_unknown_site_id_is_rejected(env, monkeypatch):
    root, c = env
    _enable(root)
    bad = dict(FR_LOCK, scope={"site_id": "BTL_999"})
    calls = _answers(monkeypatch, json.dumps(bad), json.dumps(bad))
    r = c.post("/api/assistant/propose-constraint", json={"text": "Keep site 999 open"})
    assert r.status_code == 422 and "BTL_999" in r.json()["detail"]
    assert "BTL_999" in calls[1]["body"]["messages"][-1]["content"]


def test_values_are_put_back_in_the_data_spelling(env, monkeypatch):
    root, c = env
    _enable(root)
    _answers(monkeypatch, json.dumps(dict(FR_LOCK, scope={"country": "fr"})))
    out = c.post("/api/assistant/propose-constraint", json={"text": "French sites stay open"}).json()
    assert out["proposal"]["scope"] == {"country": "FR"}


def test_unsupported_rule_becomes_custom(env, monkeypatch):
    root, c = env
    _enable(root)
    _answers(monkeypatch, json.dumps(dict(type="custom", supported=False, description="No night shifts in Italy",
                                          reason="Shift patterns are not modelled", confidence=0.8,
                                          interpretation="Italian sites never run night shifts.", questions=[])))
    out = c.post("/api/assistant/propose-constraint", json={"text": "No night shifts in Italy"}).json()
    assert out["supported"] is False and out["proposal"]["type"] == "custom"
    assert out["reason"] == "Shift patterns are not modelled"


def test_provider_error_is_502_without_the_key(env, monkeypatch):
    root, c = env
    _enable(root)

    def boom(*a, **k):
        raise llm.LLMError("provider answered HTTP 401: invalid credentials")

    monkeypatch.setattr(llm, "_http_post", boom)
    r = c.post("/api/assistant/propose-constraint", json={"text": "French sites stay open"})
    assert r.status_code == 502 and FAKE_KEY not in r.text


def test_gateway_providers_build_the_right_request(tmp_path, monkeypatch):
    for k in KEYS:
        monkeypatch.delenv(k, raising=False)
    _enable(tmp_path, "azure_openai", "LLM_MODEL=footprint-gpt\nLLM_BASE_URL=https://gateway.example.test/\n")
    s = load_settings(tmp_path)
    url, headers, body, params = llm.build_request(s, "sys", [{"role": "user", "content": "x"}])
    assert url == "https://gateway.example.test/openai/deployments/footprint-gpt/chat/completions"
    assert headers["api-key"] == FAKE_KEY and params == {"api-version": "2024-06-01"}
    assert body["messages"][0] == {"role": "system", "content": "sys"}
    _enable(tmp_path, "openai_compatible", "LLM_MODEL=some-model\nLLM_BASE_URL=https://llm.example.test/v1\n")
    url, headers, _, _ = llm.build_request(load_settings(tmp_path), "sys", [])
    assert url == "https://llm.example.test/v1/chat/completions" and headers["Authorization"] == f"Bearer {FAKE_KEY}"
    _enable(tmp_path, "openai_compatible", "LLM_MODEL=some-model\n")   # no base URL → not usable, clear message
    assert "LLM_BASE_URL" in load_settings(tmp_path).public()["message"]


def test_environment_wins_over_dotenv(tmp_path, monkeypatch):
    (tmp_path / ".env").write_text("# comment\nexport LLM_ENABLED=true\nLLM_MODEL=\"from-file\"  \n", encoding="utf-8")
    assert read_dotenv(tmp_path / ".env") == {"LLM_ENABLED": "true", "LLM_MODEL": "from-file"}
    s = load_settings(tmp_path, environ={"LLM_MODEL": "from-env"})
    assert s.enabled and s.model == "from-env"
