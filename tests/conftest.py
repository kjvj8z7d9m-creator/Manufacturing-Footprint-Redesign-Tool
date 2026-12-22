"""Session fixtures shared by the tests."""
from __future__ import annotations

import os
from pathlib import Path

import pytest

# The tests always run on the repo's own demo data folder (<repo>/data), never on a client folder set with
# FOOTPRINT_DATA_DIR or `data_dir:` in config/project.yaml (the demo generators rewrite data/raw).
os.environ["FOOTPRINT_DATA_DIR"] = str(Path(__file__).resolve().parents[1] / "data")
os.environ["FOOTPRINT_AUTO_REFRESH"] = "0"   # no background pipeline run while the tests rewrite data/raw

from tests._truth import DATA


@pytest.fixture(scope="session", autouse=True)
def _restore_round2_delivery():
    """Some P1/P2 tests regenerate the round-1 client files (which wipes data/raw).
    Put the round-2 answers file back at the end so the repo stays runnable end to end."""
    yield
    if not (DATA / "01_client_files" / "08_Client_answers_round2.xlsx").exists():
        from demo_data_generator.client_answers import generate
        generate()


@pytest.fixture(scope="session")
def round2(tmp_path_factory):
    """Round-1 files + the client's round-2 answers, ingested and quality-checked in a temporary folder
    (the repo's consolidated Excel is never overwritten by the tests)."""
    from backend.ingestion.engine import run as ingest
    from backend.ingestion.export import write_consolidated
    from backend.model.io import load_consolidated
    from backend.quality.report import run_quality, write_report
    from demo_data_generator import client_answers, messy

    messy.generate()
    answers = client_answers.generate()
    tmp = tmp_path_factory.mktemp("round2")
    xlsx = tmp / "consolidated.xlsx"
    res = write_consolidated(ingest(), xlsx)
    rep = run_quality(load_consolidated(xlsx), decisions_path=None)
    write_report(rep, xlsx, xlsx.with_name("qa_report.json"))
    return dict(dir=tmp, xlsx=res, report=rep, manifest=answers["manifest"], data=load_consolidated(xlsx))
