"""Client constraints template (workshop): download it, import a filled one as `custom` rules (never applied).

    GET  /api/constraints/template        empty template (Category, Entity / scope, Business constraint, Mandatory?, Comments)
    POST /api/constraints/import          multipart upload of a filled template → custom rules, status proposed
"""
from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Annotated, Any

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse

from backend.model.constraints_template import import_template, write_template

from .store import Paths, Store

MAX_BYTES = 5 * 1024 * 1024


def register(app: FastAPI, paths: Paths, store: Store, jobs: Any) -> None:
    @app.get("/api/constraints/template")
    def constraints_template():
        out = write_template(Path(tempfile.mkdtemp()) / "constraints_template.xlsx")
        return FileResponse(out, filename="constraints_template.xlsx",
                            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")

    @app.post("/api/constraints/import", status_code=201)
    async def constraints_import(file: Annotated[UploadFile, File()], author: Annotated[str, Form()] = "dashboard"):
        if not (file.filename or "").lower().endswith(".xlsx"):
            raise HTTPException(422, "upload the filled constraints template (.xlsx)")
        body = await file.read(MAX_BYTES + 1)
        if len(body) > MAX_BYTES or body[:2] != b"PK":
            raise HTTPException(422, "not an .xlsx file (or larger than 5 MB)")
        tmp = Path(tempfile.mkdtemp()) / "constraints.xlsx"
        tmp.write_bytes(body)
        try:
            added = import_template(tmp, paths.constraints, author=author[:60] or "dashboard")
        except ValueError as e:
            raise HTTPException(422, str(e)) from e
        return dict(added=added, note="Imported as custom rules with status proposed: shown as NOT SUPPORTED and "
                                      "never applied. Translate each into a supported rule, or flag a model extension.")
