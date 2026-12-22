"""Rule A23 (proposed): AI-assisted import of benchmark and greenfield-focus data in any format.

No network: the HTTP call to the provider is mocked. The API runs on a temporary copy of config/ and a temporary
data folder (fictional demo benchmarks), so the repo's files are never touched. Values are always read and
converted by the tool; the assistant's numbers are ignored; nothing is written before Accept.
"""
from __future__ import annotations

import json
import shutil

import pytest
import yaml
from fastapi.testclient import TestClient
from openpyxl import Workbook, load_workbook

from backend.api.app import create_app
from backend.chatbot import client as llm
from backend.chatbot.config import KEYS
from backend.location import benchmarks as bm
from demo_data_generator import benchmarks as demo
from tests._truth import ROOT

FAKE_KEY = "sk-test-not-a-real-key-789"
ENERGY_FILE = "Energy_prices_extract.xlsx"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _energy_file(path):
    wb = Workbook()
    ws = wb.active
    ws.title = "Prices"
    ws.append(["Industrial energy prices — fictional extract"])
    ws.append([])
    ws.append(["Country", "Power price (EUR/kWh)", "Gas (EUR/MWh)", "Ref. year", "Note"])
    ws.append(["France", 0.115775113, 52.141055, 2025, "same as today"])
    ws.append(["Germany", 0.2, 51.828781, 2025, "power differs"])
    ws.append(["Netherlands", 0.14041932, 47.5, 2025, "gas empty today"])
    ws.append(["Belgium", 0.13, 45, 2025, "no row today"])
    ws.append(["Atlantis", 0.1, 40, 2025, "not a country"])
    wb.save(path)
    return path


@pytest.fixture()
def env(tmp_path, monkeypatch):
    for k in KEYS:
        monkeypatch.delenv(k, raising=False)
    root, data = tmp_path / "root", tmp_path / "data"
    shutil.copytree(ROOT / "config", root / "config")
    p = demo.generate(data / "10_benchmarks" / "benchmarks.xlsx")
    wb = load_workbook(p)                       # NL gas emptied, BE energy row removed
    ws = wb["energy"]
    head = {c.value: c.column for c in ws[1]}
    for i in range(ws.max_row, 3, -1):
        if ws.cell(i, head["country"]).value == "NL":
            ws.cell(i, head["gas_per_mwh"]).value = None
        if ws.cell(i, head["country"]).value == "BE":
            ws.delete_rows(i)
    wb.save(p)
    return root, data, TestClient(create_app(root, data_dir=data))


def _enable(root):
    (root / ".env").write_text(f"LLM_ENABLED=true\nLLM_PROVIDER=anthropic\nLLM_API_KEY='{FAKE_KEY}'\n", encoding="utf-8")


def _answers(monkeypatch, *objs):
    calls: list[dict] = []
    queue = [o if isinstance(o, str) else json.dumps(o) for o in objs]

    def fake(url, headers, body, params, timeout):
        calls.append(dict(url=url, body=body))
        return {"content": [{"type": "text", "text": queue.pop(0)}]}

    monkeypatch.setattr(llm, "_http_post", fake)
    return calls


def _upload(c, path, target="benchmarks", study_id=None):
    data = dict(target=target) | (dict(study_id=study_id) if study_id else {})
    r = c.post("/api/import-assist/upload", data=data,
               files={"file": (path.name, path.read_bytes(), XLSX)})
    assert r.status_code == 201, r.text
    return r.json()


ENERGY_MAP = {"sheets": [{"sheet": "Prices", "table": "energy", "keys": {"country": {"column": "Country"}},
                          "columns": [{"column": "Power price (EUR/kWh)", "field": "electricity_per_mwh",
                                       "unit": "per_kwh_to_per_mwh", "value": 999999},
                                      {"column": "gas (eur/mwh)", "field": "gas_per_mwh", "unit": "none"}],
                          "meta": {"currency": {"const": "EUR"}, "year": {"column": "Ref. year"}},
                          "confidence": 0.9, "unmapped_columns": [{"column": "Note", "reason": "free text"}],
                          "values": {"FR": 1.0}}],
              "skipped_sheets": [], "questions": ["Are the prices before tax?"]}


def _cells(out):
    return {c["id"]: c for c in out["preview"]["cells"]}


# --------------------------------------------------------------------------- #
def test_disabled_returns_503_and_status_shows_where_the_workbook_lives(env, tmp_path):
    _, _, c = env
    up = _upload(c, _energy_file(tmp_path / ENERGY_FILE))
    r = c.post("/api/import-assist/suggest", json=dict(upload_id=up["upload_id"], target="benchmarks"))
    assert r.status_code == 503 and "AI assistant off" in r.json()["detail"]
    s = c.get("/api/location/benchmarks").json()
    assert s["path"] == "data/10_benchmarks/benchmarks.xlsx" and s["file"] == "benchmarks.xlsx"
    assert s["origin"] == "demo" and s["modified"]


def test_mapping_checked_preview_values_computed_by_the_tool_nothing_written(env, monkeypatch, tmp_path):
    root, data, c = env
    _enable(root)
    wb_path = data / "10_benchmarks" / "benchmarks.xlsx"
    before = wb_path.read_bytes()
    up = _upload(c, _energy_file(tmp_path / ENERGY_FILE))
    calls = _answers(monkeypatch, ENERGY_MAP)
    r = c.post("/api/import-assist/suggest", json=dict(upload_id=up["upload_id"], target="benchmarks"))
    assert r.status_code == 200, r.text
    out = r.json()
    m = out["mapping"][0]
    assert m["header_row"] == 2 and m["columns"][1]["column"] == "Gas (EUR/MWh)"      # the file's spelling
    cells = _cells(out)
    assert cells["energy|FR|electricity_per_mwh"]["status"] == "same"
    de = cells["energy|DE|electricity_per_mwh"]
    assert de["status"] == "conflict" and de["value"] == pytest.approx(200.0)        # 0.2 × 1000, not 999999
    assert cells["energy|NL|gas_per_mwh"]["status"] == "fill"
    assert cells["energy|BE|gas_per_mwh"]["status"] == "new_row"
    assert [u["key"] for u in out["preview"]["unresolved"]] == ["Atlantis"]
    assert out["details"][0]["unmapped_columns"] == [{"column": "Note", "reason": "free text"}]
    assert out["questions"] == ["Are the prices before tax?"]
    assert wb_path.read_bytes() == before                                              # nothing written
    user = calls[0]["body"]["messages"][0]["content"]
    assert "Power price (EUR/kWh)" in user and "Atlantis" in user
    assert "per_kwh_to_per_mwh" in calls[0]["body"]["system"] and FAKE_KEY not in json.dumps(calls[0]["body"])


def test_invalid_mapping_is_retried_once_then_422(env, monkeypatch, tmp_path):
    root, _, c = env
    _enable(root)
    up = _upload(c, _energy_file(tmp_path / ENERGY_FILE))
    bad = json.loads(json.dumps(ENERGY_MAP))
    bad["sheets"][0]["columns"][1]["column"] = "Gas EUR"             # not a header
    bad["sheets"][0]["meta"] = {}                                     # money field without currency
    bad2 = json.loads(json.dumps(ENERGY_MAP))
    bad2["sheets"][0]["columns"][0]["unit"] = "guess_x7"              # not in the allow-list
    calls = _answers(monkeypatch, bad, bad2)
    r = c.post("/api/import-assist/suggest", json=dict(upload_id=up["upload_id"], target="benchmarks"))
    assert r.status_code == 422 and "could not produce a valid import mapping" in r.json()["detail"]
    assert len(calls) == 2
    retry = calls[1]["body"]["messages"][-1]["content"]
    assert "Gas EUR" in retry and "currency" in retry
    assert "guess_x7" in r.json()["detail"]
    # a key column that resolves nothing is refused too
    wrong_key = json.loads(json.dumps(ENERGY_MAP))
    wrong_key["sheets"][0]["keys"] = {"country": {"column": "Note"}}
    _answers(monkeypatch, wrong_key, ENERGY_MAP)
    r = c.post("/api/import-assist/suggest", json=dict(upload_id=up["upload_id"], target="benchmarks"))
    assert r.status_code == 200 and r.json()["attempts"] == 2


def test_accept_merges_with_backup_source_and_keeps_unticked_conflicts(env, monkeypatch, tmp_path):
    root, data, c = env
    _enable(root)
    up = _upload(c, _energy_file(tmp_path / ENERGY_FILE))
    _answers(monkeypatch, ENERGY_MAP)
    out = c.post("/api/import-assist/suggest", json=dict(upload_id=up["upload_id"], target="benchmarks")).json()
    body = dict(upload_id=up["upload_id"], target="benchmarks", mapping=out["mapping"], author="")
    assert c.post("/api/import-assist/accept", json=body).status_code == 422             # author required
    r = c.post("/api/import-assist/accept", json=body | dict(author="Test Consultant", recipe_name="Energy extract"))
    assert r.status_code == 201, r.text
    res = r.json()
    assert res["conflicts_kept"] == ["energy|DE|electricity_per_mwh"] and res["backup"].startswith("data/10_benchmarks/benchmarks_")
    assert list((data / "10_benchmarks").glob("benchmarks_*.xlsx"))
    b = bm.load_benchmarks(data / "10_benchmarks" / "benchmarks.xlsx")
    en = b["energy"].set_index("country")
    assert en.loc["NL", "gas_per_mwh"] == pytest.approx(47.5)
    assert en.loc["BE", "electricity_per_mwh"] == pytest.approx(130) and en.loc["BE", "year"] == 2025
    assert en.loc["DE", "electricity_per_mwh"] == pytest.approx(144.431395)            # conflict not overwritten
    assert "AI-assisted import, accepted by Test Consultant" in en.loc["BE", "source"]
    assert en.loc["BE", "confidence"] == "medium"
    assert "FICTIONAL" in en.loc["NL", "source"] and "AI-assisted import" in en.loc["NL", "source"]
    assert c.get("/api/location/benchmarks").json()["origin"] == "provided"
    feed = c.get("/api/notifications").json()
    events = feed["events"] if isinstance(feed, dict) else feed
    assert any(e["kind"] == "import_assist" for e in events)
    # ticking the conflict writes it
    up2 = _upload(c, _energy_file(tmp_path / ENERGY_FILE))
    r = c.post("/api/import-assist/accept", json=dict(upload_id=up2["upload_id"], target="benchmarks",
                                                       mapping=out["mapping"], author="Test Consultant",
                                                       overwrite=["energy|DE|electricity_per_mwh"]))
    assert r.status_code == 201, r.text
    en = bm.load_benchmarks(data / "10_benchmarks" / "benchmarks.xlsx")["energy"].set_index("country")
    assert en.loc["DE", "electricity_per_mwh"] == pytest.approx(200)


def test_recipe_saved_and_reapplied_without_the_llm(env, monkeypatch, tmp_path):
    root, data, c = env
    _enable(root)
    up = _upload(c, _energy_file(tmp_path / ENERGY_FILE))
    _answers(monkeypatch, ENERGY_MAP)
    out = c.post("/api/import-assist/suggest", json=dict(upload_id=up["upload_id"], target="benchmarks")).json()
    c.post("/api/import-assist/accept", json=dict(upload_id=up["upload_id"], target="benchmarks",
                                                   mapping=out["mapping"], author="Test Consultant",
                                                   recipe_name="Energy extract"))
    rp = root / "config" / "import_recipes" / "energy_extract.yaml"
    assert rp.exists() and "accepted by Test Consultant" in rp.read_text(encoding="utf-8")
    assert yaml.safe_load(rp.read_text(encoding="utf-8"))["target"] == "benchmarks"
    (root / ".env").unlink()                                                     # assistant off
    monkeypatch.setattr(llm, "_http_post", lambda *a, **k: pytest.fail("the LLM must not be called"))
    up2 = _upload(c, _energy_file(tmp_path / ENERGY_FILE))
    assert [r["id"] for r in up2["recipes"]] == ["energy_extract"]
    r = c.post("/api/import-assist/preview", json=dict(upload_id=up2["upload_id"], target="benchmarks",
                                                        recipe="energy_extract"))
    assert r.status_code == 200, r.text
    cells = _cells(r.json())
    assert cells["energy|BE|gas_per_mwh"]["status"] == "same" and cells["energy|DE|electricity_per_mwh"]["status"] == "conflict"
    # a file with other headers does not match the recipe
    other = Workbook()
    other.active.append(["Something", "Else"])
    other.active.append(["a", 1])
    other.save(tmp_path / "other.xlsx")
    assert _upload(c, tmp_path / "other.xlsx")["recipes"] == []


def test_template_upload_replaces_with_backup_and_reports_findings(env, tmp_path):
    _, data, c = env
    good = demo.generate(tmp_path / "filled.xlsx")
    r = c.post("/api/location/benchmarks/upload", files={"file": ("filled.xlsx", good.read_bytes(), XLSX)})
    assert r.status_code == 201, r.text
    assert r.json()["backup"].startswith("data/10_benchmarks/benchmarks_") and "findings_by_severity" in r.json()
    # a template with blocking findings is refused unless confirmed
    bad = bm.write_workbook(tmp_path / "empty.xlsx", with_example=False)
    before = (data / "10_benchmarks" / "benchmarks.xlsx").read_bytes()
    r = c.post("/api/location/benchmarks/upload", files={"file": ("empty.xlsx", bad.read_bytes(), XLSX)})
    assert r.status_code == 409 and r.json()["detail"]["findings_by_severity"]["blocking"] > 0
    assert (data / "10_benchmarks" / "benchmarks.xlsx").read_bytes() == before
    r = c.post("/api/location/benchmarks/upload", data={"confirm": "true"},
               files={"file": ("empty.xlsx", bad.read_bytes(), XLSX)})
    assert r.status_code == 201 and r.json()["status"] == "blocking"
    # a file that is not the template is refused (→ AI import)
    wb = Workbook()
    wb.active.title = "Stats"
    wb.save(tmp_path / "stats.xlsx")
    r = c.post("/api/location/benchmarks/upload", files={"file": ("stats.xlsx", (tmp_path / "stats.xlsx").read_bytes(), XLSX)})
    assert r.status_code == 422


def test_greenfield_values_import_into_a_study(env, monkeypatch, tmp_path):
    root, data, c = env
    _enable(root)
    r = c.post("/api/greenfield-focus/studies", json=dict(label="Zone study", region="Europe East", candidates=[
        dict(name="Alpha Park", country="PL", region="Zone North", lat=51.1, lon=17.0),
        dict(name="Beta Park", country="PL", region="Zone South", lat=50.1, lon=19.9),
        dict(name="Gamma Park", country="CZ", region="Zone North", lat=50.0, lon=14.4)]))
    assert r.status_code == 201, r.text
    sid = r.json()["study"]["study_id"]
    assert c.get("/api/greenfield-focus/config").json()["studies_dir"] == "data/09_greenfield_focus"
    f = tmp_path / "Regional_labour_stats.csv"
    f.write_text("Zone;Skilled workers (people);Turnover (%)\nZone North;12 500;14,5\nZone South;8 000;9\n"
                 "Zone West;1 000;3\n", encoding="utf-8")
    up = _upload(c, f, "greenfield_focus", sid)
    answer = {"sheets": [{"sheet": "csv", "table": "values", "keys": {"region": {"column": "Zone"}},
                          "columns": [{"column": "Skilled workers (people)", "field": "skilled_operators",
                                       "unit": "unit_to_thousand"},
                                      {"column": "Turnover (%)", "field": "labour_market_tension", "unit": "none"}]}],
              "questions": []}
    calls = _answers(monkeypatch, answer)
    out = c.post("/api/import-assist/suggest", json=dict(upload_id=up["upload_id"], target="greenfield_focus",
                                                          study_id=sid))
    assert out.status_code == 200, out.text
    sys_prompt = calls[0]["body"]["system"]
    assert "skilled_operators" in sys_prompt and "Alpha Park" in sys_prompt
    o = out.json()
    cells = _cells(o)
    assert cells["values|CAND_01|skilled_operators"]["value"] == pytest.approx(12.5)
    assert cells["values|CAND_03|skilled_operators"]["value"] == pytest.approx(12.5)     # same zone
    assert cells["values|CAND_02|labour_market_tension"]["value"] == pytest.approx(9)
    assert [u["key"] for u in o["preview"]["unresolved"]] == ["Zone West"]
    r = c.post("/api/import-assist/accept", json=dict(upload_id=up["upload_id"], target="greenfield_focus",
                                                       study_id=sid, mapping=o["mapping"], author="Test Consultant"))
    assert r.status_code == 201, r.text
    vals = {(v["candidate_id"], v["criterion_id"]): v for v in c.get(f"/api/greenfield-focus/studies/{sid}").json()["values"]}
    v = vals[("CAND_01", "labour_market_tension")]
    assert v["value"] == pytest.approx(14.5) and "AI-assisted import, accepted by Test Consultant" in v["source"]
    assert len(vals) == 6
