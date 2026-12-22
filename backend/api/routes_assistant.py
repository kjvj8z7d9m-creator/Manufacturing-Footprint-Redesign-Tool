"""Optional AI assistant (P6): describe a rule in plain words → a structured constraint proposal.

    GET  /api/assistant/status               {enabled, provider, model, message} — never the key
    POST /api/assistant/propose-constraint   {text} → proposal + preview of its effect (nothing is saved)

The proposal is saved, if the user wants, through POST /api/constraints (always created as `proposed`).
Settings are read at each call (environment, then `.env` at the repo root), so no restart is needed.
"""
from __future__ import annotations

from typing import Any

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

from backend.chatbot.client import LLMError
from backend.chatbot.config import load_settings
from backend.chatbot.translator import ProposalError, build_context, propose_constraint

from .store import Paths, Store, clean


class ProposeIn(BaseModel):
    text: str


def register(app: FastAPI, paths: Paths, store: Store, jobs: Any = None) -> None:
    @app.get("/api/assistant/status")
    def assistant_status():
        return load_settings(paths.root).public()

    @app.post("/api/assistant/propose-constraint")
    def assistant_propose(body: ProposeIn):
        settings = load_settings(paths.root)
        problem = settings.problem()
        if problem:
            raise HTTPException(503, problem)
        try:
            data = store.consolidated()
        except Exception:  # noqa: BLE001 — without data the proposal is still possible, unchecked against ids
            data = None
        try:
            return clean(propose_constraint(body.text, build_context(data), settings))
        except ProposalError as e:
            raise HTTPException(422, str(e) + (f" — {'; '.join(e.errors)}" if e.errors else "")) from e
        except LLMError as e:
            raise HTTPException(502, f"AI assistant: {e}") from e
