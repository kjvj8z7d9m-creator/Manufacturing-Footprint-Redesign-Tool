"""Download the data behind any table or chart of the dashboard as an Excel file.

The browser sends the rows it displays (already filtered and sorted); the server only formats them. Nothing is
stored: the workbook is built in memory."""
from __future__ import annotations

import io
import re
from datetime import datetime

import pandas as pd
from fastapi import FastAPI, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from backend.reporting.xlsx_style import style_table, title_block

MAX_ROWS = 200_000


class Sheet(BaseModel):
    name: str = "data"
    rows: list[dict] = Field(default_factory=list)


class ExportRequest(BaseModel):
    filename: str = "export"
    sheets: list[Sheet]


def _safe(name: str, n: int = 31) -> str:
    return (re.sub(r"[\[\]:*?/\\]", " ", name).strip() or "data")[:n]


def workbook(req: ExportRequest) -> bytes:
    if not req.sheets or sum(len(s.rows) for s in req.sheets) > MAX_ROWS:
        raise HTTPException(400, f"between 1 sheet and {MAX_ROWS} rows")
    buf = io.BytesIO()
    used: set[str] = set()
    with pd.ExcelWriter(buf, engine="openpyxl") as xw:
        for sh in req.sheets:
            name = _safe(sh.name)
            i = 2
            while name in used:
                name = _safe(f"{sh.name[:27]} ({i})")
                i += 1
            used.add(name)
            df = pd.DataFrame(sh.rows)
            df.to_excel(xw, sheet_name=name, index=False, startrow=3)
            ws = xw.sheets[name]
            title_block(ws, sh.name, f"{req.filename} · exported {datetime.now():%Y-%m-%d %H:%M} · fictional data")
            style_table(ws, header_row=4)
    return buf.getvalue()


def register(app: FastAPI) -> None:
    @app.post("/api/export/xlsx")
    def export_xlsx(req: ExportRequest):
        data = workbook(req)
        fname = re.sub(r"[^A-Za-z0-9_.-]+", "_", req.filename).strip("_") or "export"
        return StreamingResponse(io.BytesIO(data), headers={"Content-Disposition": f'attachment; filename="{fname}.xlsx"'},
                                 media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
