"""Rule A22 (proposed): AI suggestions for ingestion — mapping, label matching, gap-bridging estimates.

No network: the HTTP call to the provider is mocked. The API runs on a temporary copy of config/ and of the
consolidated data (one value blanked, a few validation-log items added), so the repo's files are never touched.
Every suggestion writes nothing; only the accept-* endpoints write, with the consultant's name.
"""
from __future__ import annotations

import json
import shutil

import pandas as pd
import pytest
import yaml
from fastapi.testclient import TestClient
from openpyxl import Workbook

from backend.api.app import create_app
from backend.chatbot import client as llm
from backend.chatbot.config import KEYS
from backend.ingestion import config_writers as cw
from backend.ingestion import corrections as corr
from backend.ingestion import normalize as nz
from backend.model.io import load_consolidated
from backend.paths import sub
from backend.quality.validation import build_validation_log
from tests._truth import ROOT

FAKE_KEY = "sk-test-not-a-real-key-456"
NEW_FILE = "09_Plant_overheads.xlsx"

ITEMS = [
    dict(item_id="V-site0001", category="unrecognised_label", severity="warning", owner="consultant",
         status="to_validate", table="sites", key="DND", field="site_unresolved", current_value="DND",
         description="[S02] site_unresolved: Site label not recognised (bottling) — add it to config/site_aliases.csv",
         suggested_action="See 02_Site_PnL_FY25.xlsx!RoW (kEUR)!A7"),
    dict(item_id="V-vocab001", category="unrecognised_label", severity="warning", owner="consultant",
         status="to_validate", table="products", key="Reserva", field="value_unrecognised", current_value="Reserva",
         description="[S02] value_unrecognised: Value not in the 'quality' vocabulary",
         suggested_action="See 03_Product_master.xlsx!Products!D12"),
    dict(item_id="V-cntry001", category="unrecognised_label", severity="warning", owner="consultant",
         status="to_validate", table="demand", key="Pays-Bas du Sud", field="country_unresolved",
         current_value="Pays-Bas du Sud", description="[S02] country_unresolved: Country not in the country master",
         suggested_action="See 04_Market_sales_FY25.csv!L40"),
    dict(item_id="V-prod0001", category="unrecognised_label", severity="warning", owner="consultant",
         status="to_validate", table="demand", key="ABC", field="product_unresolved", current_value="ABC",
         description="[S02] product_unresolved: Unreadable item code", suggested_action="See x"),
    dict(item_id="V-miss0001", category="missing_data", severity="blocking", owner="client", status="to_validate",
         table="sites", key="BTL_003", field="fixed_cost_eur", current_value="",
         description="[C03] Fixed cost missing: the saving of a closure would be understated at 0",
         suggested_action="Get the site P&L"),
    dict(item_id="V-row00001", category="missing_data", severity="blocking", owner="client", status="to_validate",
         table="dry_goods_cost", key="Oceania|Premium", field="", current_value="",
         description="[C02] Dry goods cost missing for a bottling region", suggested_action="Fill in the template"),
]


@pytest.fixture(scope="module")
def data_dir(tmp_path_factory):
    """Consolidated data with BTL_003 fixed cost blanked, the validation log + test items, one unmapped raw file."""
    d = tmp_path_factory.mktemp("ai_data")
    src = ROOT / "data" / "03_consolidated"
    (sub(d, "consolidated")).mkdir()
    sheets = pd.read_excel(src / "consolidated.xlsx", sheet_name=None, keep_default_na=False, na_values=[""])
    s = sheets["sites"]
    s["fixed_cost_eur"] = s["fixed_cost_eur"].astype(object)
    s.loc[s.site_id == "BTL_003", "fixed_cost_eur"] = None
    with pd.ExcelWriter(sub(d, "consolidated") / "consolidated.xlsx") as w:
        for name, df in sheets.items():
            df.to_excel(w, sheet_name=name, index=False)
    qa = json.loads((src / "qa_report.json").read_text(encoding="utf-8"))
    qa["validation_log"] = qa.get("validation_log", []) + ITEMS
    (sub(d, "consolidated") / "qa_report.json").write_text(json.dumps(qa), encoding="utf-8")
    sub(d, "raw").mkdir(parents=True, exist_ok=True)
    wb = Workbook()
    ws = wb.active
    ws.title = "Overheads"
    ws.append(["Plant overheads FY25 — fictional"])
    ws.append([])
    ws.append(["Plant", "Overhead (kEUR)", "Closure estimate (kEUR)", "Comment"])
    ws.append(["Arv. Stirling", 16745, 29877, "a very long comment that will certainly be truncated before sending"])
    ws.append(["Perth plant", 10129, 17167, ""])
    ws.append(["Total", 26874, 47044, ""])
    wb.create_sheet("Notes").append(["Free text only"])
    wb.save(sub(d, "raw") / NEW_FILE)
    return d


@pytest.fixture()
def env(tmp_path, monkeypatch, data_dir):
    for k in KEYS:
        monkeypatch.delenv(k, raising=False)
    shutil.copytree(ROOT / "config", tmp_path / "config")
    return tmp_path, TestClient(create_app(tmp_path, data_dir=data_dir))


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


def _config_snapshot(root) -> dict:
    files = ["mapping.yaml", "site_aliases.csv", "manual_corrections.csv", "reference/vocabulary.yaml"]
    return {f: (root / "config" / f).read_text(encoding="utf-8") for f in files}


MAPPING_OK = {"sources": [{"sheet": "Overheads", "table": "sites", "confidence": 0.8,
                           "columns": {"site_id": {"from": "Plant", "resolve": "site", "site_type": "bottling"},
                                       "fixed_cost_eur": {"from": "Overhead (kEUR)", "parse": "float",
                                                          "multiply": 1000},
                                       "closure_cost_eur": {"from": "closure estimate (keur)", "parse": "float",
                                                            "multiply": 1000}},
                           "drop_rows": {"column": "Plant", "regex": "^(total|subtotal)"},
                           "unmapped_columns": [{"column": "Comment", "reason": "free text"}]}],
              "skipped_sheets": [{"sheet": "Notes", "reason": "no data"}], "questions": []}


# --------------------------------------------------------------------------- #
def test_disabled_returns_503_everywhere(env):
    root, c = env
    assert c.post("/api/assistant/suggest-mapping", json={"file": NEW_FILE}).status_code == 503
    assert c.post("/api/assistant/suggest-labels", json={"item_ids": ["V-site0001"]}).status_code == 503
    r = c.post("/api/assistant/suggest-estimate", json={"item_id": "V-miss0001"})
    assert r.status_code == 503 and "AI assistant off" in r.json()["detail"]


# --------------------------------------------------------------------------- #
# 1) mapping
# --------------------------------------------------------------------------- #
def test_files_list_shows_the_unmapped_file(env):
    _, c = env
    f = {x["name"]: x for x in c.get("/api/project/files").json()["files"]}
    assert f[NEW_FILE]["used_by_mapping"] is False


def test_mapping_proposal_checked_against_headers_and_schema_nothing_written(env, monkeypatch):
    root, c = env
    _enable(root)
    before = _config_snapshot(root)
    calls = _answers(monkeypatch, MAPPING_OK)
    r = c.post("/api/assistant/suggest-mapping", json={"file": NEW_FILE})
    assert r.status_code == 200, r.text
    out = r.json()
    e = out["sources"][0]["entry"]
    assert e["id"] == "ai_09_plant_overheads_overheads" and e["header_row"] == 2 and e["sheet"] == "Overheads"
    assert e["columns"]["closure_cost_eur"]["from"] == "Closure estimate (kEUR)"     # put back in the file's spelling
    assert [u["column"] for u in out["sources"][0]["unmapped_columns"]] == ["Comment"]
    assert out["skipped_sheets"][0]["sheet"] == "Notes"
    assert _config_snapshot(root) == before                                        # nothing written
    # what was sent: headers, truncated sample rows, the contract — and never the key in the body
    user = calls[0]["body"]["messages"][0]["content"]
    assert "Overhead (kEUR)" in user and "Arv. Stirling" in user and "certainly be truncated" not in user
    assert "closure_cost_eur" in calls[0]["body"]["system"] and FAKE_KEY not in json.dumps(calls[0]["body"])


def test_invalid_mapping_is_retried_once_then_422(env, monkeypatch):
    root, c = env
    _enable(root)
    bad = json.loads(json.dumps(MAPPING_OK))
    bad["sources"][0]["columns"]["fixed_cost_eur"]["from"] = "Overhead EUR"    # not a header
    bad["sources"][0]["columns"]["capacity_bottles"] = {"from": "Plant"}         # not a field of sites
    calls = _answers(monkeypatch, bad, bad)
    r = c.post("/api/assistant/suggest-mapping", json={"file": NEW_FILE})
    assert r.status_code == 422 and "could not produce a valid mapping" in r.json()["detail"]
    assert len(calls) == 2
    retry = calls[1]["body"]["messages"][-1]["content"]
    assert "Overhead EUR" in retry and "capacity_bottles" in retry
    # a retry that fixes the answer is accepted
    calls = _answers(monkeypatch, {"sources": [{"sheet": "Overheads", "table": "sites", "columns": {}}]}, MAPPING_OK)
    r = c.post("/api/assistant/suggest-mapping", json={"file": NEW_FILE})
    assert r.status_code == 200 and r.json()["attempts"] == 2


def test_missing_key_field_is_an_error(env, monkeypatch):
    root, c = env
    _enable(root)
    bad = {"sources": [{"sheet": "Overheads", "table": "sites",
                        "columns": {"fixed_cost_eur": {"from": "Overhead (kEUR)", "parse": "float"}}}]}
    _answers(monkeypatch, bad, bad)
    r = c.post("/api/assistant/suggest-mapping", json={"file": NEW_FILE})
    assert r.status_code == 422 and "site_id" in r.json()["detail"]


def test_accept_mapping_appends_a_commented_block_and_a_mapped_file_is_refused(env, monkeypatch):
    root, c = env
    _enable(root)
    _answers(monkeypatch, MAPPING_OK)
    out = c.post("/api/assistant/suggest-mapping", json={"file": NEW_FILE}).json()
    before = (root / "config" / "mapping.yaml").read_text(encoding="utf-8")
    entries = [s["entry"] for s in out["sources"]]
    assert c.post("/api/assistant/accept-mapping", json={"file": NEW_FILE, "sources": entries, "author": " "}
                  ).status_code == 422
    r = c.post("/api/assistant/accept-mapping", json={"file": NEW_FILE, "sources": entries, "author": "Consultant B"})
    assert r.status_code == 201, r.text
    text = (root / "config" / "mapping.yaml").read_text(encoding="utf-8")
    assert text.startswith(before)                                           # earlier content and comments kept
    assert "# proposed by AI assistant, accepted by Consultant B on " in text
    m = yaml.safe_load(text)
    new = [s for s in m["sources"] if s["id"] == "ai_09_plant_overheads_overheads"][0]
    assert new["file"] == "{raw}/" + NEW_FILE and new["header_row"] == 2
    assert new["columns"]["fixed_cost_eur"] == {"from": "Overhead (kEUR)", "parse": "float", "multiply": 1000}
    assert new["drop_rows"] == {"column": "Plant", "regex": "^(total|subtotal)"}
    files = {x["name"]: x for x in c.get("/api/project/files").json()["files"]}
    assert files[NEW_FILE]["used_by_mapping"] is True
    assert c.post("/api/assistant/suggest-mapping", json={"file": NEW_FILE}).status_code == 409
    # an edited entry that no longer matches the file is refused at accept time
    (root / "config" / "mapping.yaml").write_text(before, encoding="utf-8")
    bad = [dict(entries[0], columns=dict(entries[0]["columns"], site_id={"from": "Site"}))]
    r = c.post("/api/assistant/accept-mapping", json={"file": NEW_FILE, "sources": bad, "author": "Consultant B"})
    assert r.status_code == 422 and (root / "config" / "mapping.yaml").read_text(encoding="utf-8") == before


def test_csv_preview_reads_separator_and_header(tmp_path):
    from backend.chatbot.mapping_assist import preview_file
    p = tmp_path / "x.csv"
    p.write_text("\ufeffCountry;Item;Volume;Unit\nNZ;PRD_0142;6692,9;cs9L\n", encoding="utf-8")
    pv = preview_file(p, {})
    assert pv["csv"] == {"sep": ";", "decimal": ",", "encoding": "utf-8-sig"}
    assert pv["sheets"][0]["headers"] == ["Country", "Item", "Volume", "Unit"]


# --------------------------------------------------------------------------- #
# 2) labels
# --------------------------------------------------------------------------- #
def test_label_suggestions_unknown_site_rejected_nothing_written(env, monkeypatch):
    root, c = env
    _enable(root)
    before = _config_snapshot(root)
    first = {"suggestions": [
        {"item_id": "V-site0001", "target": "BTL_999", "confidence": 0.9, "reason": "Dundee"},
        {"item_id": "V-vocab001", "target": "premium", "confidence": 0.8, "reason": "Spanish for reserve"},
        {"item_id": "V-cntry001", "target": None, "confidence": 0.7, "reason": "no such country"}]}
    calls = _answers(monkeypatch, first, first)
    r = c.post("/api/assistant/suggest-labels", json={"item_ids": ["V-site0001", "V-vocab001", "V-cntry001",
                                                                   "V-prod0001"]})
    assert r.status_code == 200, r.text
    out = {s["item_id"]: s for s in r.json()["suggestions"]}
    assert len(calls) == 2 and "BTL_999" in calls[1]["body"]["messages"][-1]["content"]
    assert out["V-site0001"]["target"] is None and "BTL_999" in out["V-site0001"]["rejected"]
    assert out["V-vocab001"]["target"] == "Premium"                    # put back in the vocabulary's spelling
    assert out["V-cntry001"]["target"] is None and not out["V-cntry001"]["rejected"]
    assert r.json()["unsupported"][0]["item_id"] == "V-prod0001"
    assert "BTL_003" in calls[0]["body"]["messages"][0]["content"]     # bottling site candidates were sent
    assert "fixed_cost" not in calls[0]["body"]["messages"][0]["content"]
    assert _config_snapshot(root) == before


def test_accept_label_writes_aliases_marked_ai_suggested(env):
    root, c = env
    r = c.post("/api/assistant/accept-label", json={"item_id": "V-site0001", "target": "BTL_999", "author": "B"})
    assert r.status_code == 422                                         # never an unknown target
    r = c.post("/api/assistant/accept-label", json={"item_id": "V-site0001", "target": "BTL_003",
                                                     "author": "Consultant B", "reason": "DND = Dundee"})
    assert r.status_code == 201, r.text
    aliases = pd.read_csv(root / "config" / "site_aliases.csv", dtype=str, keep_default_na=False)
    row = aliases[aliases.label_in_client_file == "DND"].iloc[0]
    assert row.site_id == "BTL_003" and row.comment.startswith("ai_suggested: accepted by Consultant B")
    assert nz.load_site_aliases(root / "config" / "site_aliases.csv")["DND"] == "BTL_003"
    assert c.post("/api/assistant/accept-label", json={"item_id": "V-site0001", "target": "BTL_003",
                                                        "author": "B"}).status_code == 422      # already there
    r = c.post("/api/assistant/accept-label", json={"item_id": "V-vocab001", "target": "Premium",
                                                     "author": "Consultant B", "reason": "reserve"})
    assert r.status_code == 201, r.text
    vpath = root / "config" / "reference" / "vocabulary.yaml"
    vtext = vpath.read_text(encoding="utf-8")
    assert '# ai_suggested: "reserva" → Premium, accepted by Consultant B' in vtext
    assert "# Normalisation vocabulary" in vtext                         # comments kept
    assert "reserva" in nz.load_vocabulary(vpath)["quality"]["Premium"]


def test_vocabulary_and_country_aliases_are_read_by_the_loaders(tmp_path, monkeypatch):
    vpath = tmp_path / "vocabulary.yaml"
    shutil.copy(ROOT / "config" / "reference" / "vocabulary.yaml", vpath)
    cw.add_vocabulary_variant(vpath, "category", "Tequila", "Mezcal-Tequila", "Consultant B", "client wording")
    cw.add_country_alias(vpath, "Pays-Bas du Sud", "NL", set(nz.countries().iso2), "Consultant B", "client wording")
    with pytest.raises(cw.ConfigWriteError):
        cw.add_country_alias(vpath, "Nowhere", "QQ", set(nz.countries().iso2), "Consultant B", "x")
    with pytest.raises(cw.ConfigWriteError):
        cw.add_vocabulary_variant(vpath, "quality", "Premium", "prem", "Consultant B", "already there")
    vocab = nz.load_vocabulary(vpath)
    monkeypatch.setattr(nz, "vocabulary", lambda: vocab)
    assert nz.from_vocab("category", "mezcal tequila") == "Tequila"
    assert nz.from_vocab("quality", "Original") == "Original"
    res = nz.CountryResolver(nz.countries(), vocab.get("country_aliases"))
    assert res.resolve("Pays-Bas du Sud") == "NL" and res.resolve("France") == "FR"
    # an alias never overrides the country master, an unknown ISO2 is ignored
    res = nz.CountryResolver(nz.countries(), {"France": "DE", "Atlantis": "QQ"})
    assert res.resolve("France") == "FR" and res.resolve("Atlantis") is None


def test_repo_vocabulary_still_loads():
    vocab = nz.load_vocabulary()
    assert vocab["country_aliases"] is None and "Premium" in vocab["quality"]


# --------------------------------------------------------------------------- #
# 3) estimates
# --------------------------------------------------------------------------- #
PEERS = ["BTL_001", "BTL_002", "BTL_004"]


def test_estimate_value_is_computed_by_our_code_and_the_llm_value_ignored(env, monkeypatch, data_dir):
    root, c = env
    _enable(root)
    before = _config_snapshot(root)
    calls = _answers(monkeypatch, {"method": "peer_median", "peers": PEERS, "value": 99, "confidence": 0.5,
                                   "rationale": "Scottish sites of similar size",
                                   "question_to_client": "What is the FY25 fixed cost of Dundee?"})
    r = c.post("/api/assistant/suggest-estimate", json={"item_id": "V-miss0001"})
    assert r.status_code == 200, r.text
    out = r.json()
    sites = load_consolidated(sub(data_dir, "consolidated") / "consolidated.xlsx")["sites"].set_index("site_id")
    expected = float(f"{sites.loc[PEERS, 'fixed_cost_eur'].median():.4g}")
    assert out["value"] == expected != 99 and out["assistant_value_ignored"] is True
    assert [p["key"] for p in out["peers"]] == PEERS and out["method"] == "peer_median"
    sent = calls[0]["body"]["messages"][0]["content"]
    assert "BTL_003" in sent and "fixed_cost_eur=" in sent        # peer values are sent (documented)
    assert _config_snapshot(root) == before                       # nothing written before accept


def test_estimate_ratio_and_invalid_hypotheses(env, monkeypatch):
    root, c = env
    _enable(root)
    _answers(monkeypatch, {"method": "ratio_to_peers", "peers": ["BTL_001"], "driver": "line_capacity_bottles",
                           "rationale": "fixed cost per bottle of capacity", "confidence": 0.6})
    out = c.post("/api/assistant/suggest-estimate", json={"item_id": "V-miss0001"}).json()
    assert out["method"] == "ratio_to_peers" and out["peers"][0]["driver"] > 0
    assert "line_capacity_bottles of the target" in out["formula"]
    # a method outside the allow-list, a peer of another site type or the target itself → retried, then 422
    calls = _answers(monkeypatch, {"method": "gut_feeling", "peers": PEERS},
                     {"method": "peer_mean", "peers": ["BTL_003", "DST_001"]})
    r = c.post("/api/assistant/suggest-estimate", json={"item_id": "V-miss0001"})
    assert r.status_code == 422 and len(calls) == 2
    assert "gut_feeling" in calls[1]["body"]["messages"][-1]["content"]
    # a missing ROW cannot be estimated (a correction never creates a row)
    r = c.post("/api/assistant/suggest-estimate", json={"item_id": "V-row00001"})
    assert r.status_code == 422 and "never creates a row" in r.json()["detail"]


def test_accept_estimate_writes_a_tagged_correction_recomputed_server_side(env, data_dir):
    root, c = env
    body = dict(item_id="V-miss0001", method="peer_median", peers=PEERS, rationale="Scottish sites",
                question="What is the FY25 fixed cost of Dundee?", author="Consultant B", value=1)
    assert c.post("/api/assistant/accept-estimate", json=dict(body, author="")).status_code == 422
    r = c.post("/api/assistant/accept-estimate", json=body)
    assert r.status_code == 201, r.text
    df = corr.load(root / "config" / "manual_corrections.csv")
    row = df.iloc[-1]
    sites = load_consolidated(sub(data_dir, "consolidated") / "consolidated.xlsx")["sites"].set_index("site_id")
    assert float(row.value) == float(f"{sites.loc[PEERS, 'fixed_cost_eur'].median():.4g}")   # not the 1 sent
    assert (row.table, row.key, row.field, row.author) == ("sites", "BTL_003", "fixed_cost_eur", "Consultant B")
    assert row.reason.startswith("AI-assisted estimate: peer_median — Scottish sites")
    assert "to confirm with the client: What is the FY25 fixed cost of Dundee?" in row.reason


def test_estimate_correction_is_flagged_as_an_estimate_in_the_validation_log():
    lineage = pd.DataFrame([
        dict(table="sites", key="BTL_003", field="fixed_cost_eur", value=12e6, source_type="consultant_correction",
             source_id="manual_corrections.csv:L2",
             ref="by B on 2026-12-22: AI-assisted estimate: peer_median — peers | fills an empty value"),
        dict(table="sites", key="BTL_004", field="fixed_cost_eur", value=6e6, source_type="consultant_correction",
             source_id="manual_corrections.csv:L3", ref="by B on 2026-12-22: plant controller | fills an empty value"),
    ])
    log = build_validation_log(pd.DataFrame(columns=["check_id", "family", "severity", "table", "key", "message",
                                                     "field", "value", "action"]), lineage, {}, {}).set_index("key")
    est, man = log.loc["BTL_003"], log.loc["BTL_004"]
    assert (est.category, est.severity, est.owner, est.status) == ("manual_correction", "warning", "client",
                                                                   "to_validate")
    assert est.description.startswith("ESTIMATE (AI-assisted, to confirm with the client)")
    assert (man.severity, man.owner, man.status) == ("info", "consultant", "for_information")


def test_numeric_hypotheses_need_logic_and_confirmation():
    from backend.chatbot import mapping_assist as ma
    errors: list[str] = []
    ma._check_rule("sites", "fixed_cost_eur", {"const": 500000}, ["Site"], False, errors)
    assert any("hypothesis" in e for e in errors)                        # no logic given → refused
    errors = []
    ma._check_rule("sites", "fixed_cost_eur", {"const": 500000, "why": "same overhead as the sister site stated in the title"},
                   ["Site"], False, errors)
    assert not errors
    errors = []
    ma._check_rule("sites", "site_type", {"const": "bottling"}, ["Site"], False, errors)
    assert not errors                                                    # text constant: not a hypothesis
    srcs = [{"id": "s1", "table": "sites", "columns": {
        "fixed_cost_eur": {"from": "Site", "multiply": 1.07, "why": "EUR per USD at the file date"},
        "closure_cost_eur": {"from": "Site", "multiply": 1000}}}]
    hy = ma.find_hypotheses(srcs)
    assert [h["key"] for h in hy] == ["s1.fixed_cost_eur"] and hy[0]["kind"] == "conversion factor"
    assert "why" not in ma._strip_why(srcs)[0]["columns"]["fixed_cost_eur"]
