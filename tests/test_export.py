import io

import pandas as pd
from fastapi.testclient import TestClient

from backend.api.app import create_app


def test_export_xlsx_roundtrip(tmp_path):
    client = TestClient(create_app(tmp_path))
    body = {"filename": "sites today", "sheets": [{"name": "Sites: today", "rows": [{"site": "A", "volume": 1.5}, {"site": "B", "volume": 2}]}]}
    r = client.post("/api/export/xlsx", json=body)
    assert r.status_code == 200
    assert "sites_today.xlsx" in r.headers["content-disposition"]
    df = pd.read_excel(io.BytesIO(r.content), sheet_name=None, header=3)
    assert list(df) == ["Sites  today"]
    assert df["Sites  today"].volume.sum() == 3.5


def test_export_refuses_empty(tmp_path):
    client = TestClient(create_app(tmp_path))
    assert client.post("/api/export/xlsx", json={"sheets": []}).status_code == 400
