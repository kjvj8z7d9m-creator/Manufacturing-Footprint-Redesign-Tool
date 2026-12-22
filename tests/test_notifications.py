from backend.api import notifications as n


def test_log_read_newest_first_and_cap(tmp_path, monkeypatch):
    monkeypatch.setattr(n, "MAX_EVENTS", 5)
    for i in range(8):
        n.log(tmp_path, "files", f"event {i}")
    ev = n.read(tmp_path)
    assert [e["title"] for e in ev] == [f"event {i}" for i in (7, 6, 5, 4, 3)]
    assert {"id", "ts", "user", "host", "level", "link"} <= set(ev[0])


def test_job_finished_titles(tmp_path):
    ok = n.job_finished(tmp_path, "pipeline", None, "done", "automatic", 42)
    ko = n.job_finished(tmp_path, "optimise", "opti", "failed")
    assert ok["title"] == "Data updated" and ok["level"] == "success" and "automatic" in ok["detail"]
    assert ko["title"] == "Optimisation failed" and ko["level"] == "error" and ko["link"] == "results"


def test_unreadable_line_skipped(tmp_path):
    (tmp_path / n.FILE).parent.mkdir(parents=True, exist_ok=True)
    (tmp_path / n.FILE).write_text('{"title": "a"}\nnot json\n')
    assert [e["title"] for e in n.read(tmp_path)] == ["a"]
