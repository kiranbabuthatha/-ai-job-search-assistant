"""The whole run with fake sources, fake Claude and a fake Google: no network, no tokens."""
from datetime import date

import pytest
from test_sheet import FakeGoogle

from jobagent import documents, pipeline
from jobagent.config import ROOT, Config
from jobagent.llm import LimitReached
from jobagent.models import Job
from jobagent.sheet import COLUMNS
from jobagent.store import Store


class Drive(FakeGoogle):
    applied = []

    def __init__(self):
        super().__init__()
        self.uploads = []

    def applied_before(self):
        return self.applied

    def folder(self, name):
        return {"id": name}

    def upload(self, path, folder_id):
        self.uploads.append(path)
        return {"webViewLink": f"https://drive.test/{path.name}"}


def jobs():
    make = lambda c, t, loc="Berlin, Germany", **k: Job("test", c, t, f"https://x.test/{c}", loc, "You work with SQL and A/B tests.", posted=date.today().isoformat(), **k)
    return [make("Acme", "Senior Product Analyst"), make("Acme", "Product Data Analyst"), make("Beta", "Technical SEO Manager"),
            make("Gamma", "Product Analyst"), make("Delta", "Product Analyst", "New York, USA")]


@pytest.fixture
def world(tmp_path, monkeypatch):
    g, store, cfg = Drive(), Store(tmp_path / "t.db"), Config(ROOT / "config.example.yaml")
    cfg["resumes_approved"], cfg["sources"]["web_search"] = True, False
    calls = {"score": 0, "docs": []}

    def score(llm, cfg_, group):
        calls["score"] += len(group)
        return {j.job_id: {"id": j.job_id, "score": 40 if j.company == "Gamma" else 80, "gaps": ["dbt"], "met": [], "reason": "r"} for j in group}

    def make(cfg_, llm, store_, job, result, row):
        calls["docs"].append((job.company, job.title, row))
        folder = tmp_path / job.company
        folder.mkdir(exist_ok=True)
        for k in ("CV.pdf", "CoverLetter.pdf", "CV.docx"):
            (folder / f"{job.company}_{k}").write_text("x")
        return {"status": "Ready to Apply", "folder": folder, "problems": []}

    monkeypatch.setattr(pipeline, "Google", lambda cfg_: g)
    monkeypatch.setattr("jobagent.sheet.time.sleep", lambda s: None)
    monkeypatch.setattr(pipeline.Run, "fetch", lambda self: jobs())
    monkeypatch.setattr(pipeline.scorer, "score", score)
    monkeypatch.setattr(pipeline.writer, "describe", lambda *a: {"about": "About.", "products": "Not stated"})
    monkeypatch.setattr(documents, "make", make)
    go = lambda **k: (lambda r: (r.go(), r)[1])(pipeline.Run(cfg, store, **k))
    return g, cfg, calls, go


def column(g, name):
    return [r[COLUMNS.index(name)] for r in g.data["Sheet1"][1:]]


def test_second_run_adds_nothing_and_keeps_edits(world):
    g, cfg, calls, go = world
    go()
    assert sorted(column(g, "Job Role")) == ["Product Data Analyst\nAcme", "Senior Product Analyst\nAcme", "Technical SEO Manager\nBeta"]
    assert len(calls["docs"]) == 2, "one document set per company per day"
    assert calls["score"] == 4, "the New York job never reaches the scorer"
    n = column(g, "Status").index("Ready to Apply") + 2
    g.edit(n, "Notes", "Called them")
    before = [list(r) for r in g.data["Sheet1"]]
    go()
    assert g.data["Sheet1"] == before and calls["score"] == 4 and len(calls["docs"]) == 2
    g.edit(n, "Status", "Applied")                          # the row leaves the main tab and is not added again
    go()
    go()
    assert g.data["Sheet1"] == before[:n - 1] + before[n:] and len(g.data["Applied"]) == 2 and calls["score"] == 4 and len(calls["docs"]) == 2


def test_row_exists_before_documents_and_edits_reach_the_writer(world, monkeypatch):
    g, cfg, calls, go = world
    cfg["scoring"]["max_documents_per_day"] = 0
    go()
    assert column(g, "Status") == ["New"] * 3 and calls["docs"] == []
    g.edit(2, "Products Supported", "My own note")
    company = column(g, "Job Role")[0].split("\n")[-1]
    cfg["scoring"]["max_documents_per_day"] = 5
    go()
    assert any(c == company and row["Products Supported"] == "My own note" for c, _, row in calls["docs"])


def test_skipped_and_applied_jobs_get_no_documents(world):
    g, cfg, calls, go = world
    g.applied = [("Beta", "Technical SEO Manager")]
    cfg["scoring"]["max_documents_per_day"] = 0
    go()
    assert not any("Beta" in r for r in column(g, "Job Role"))
    for n in (2, 3):
        g.edit(n, "Status", "Skipped")
    cfg["scoring"]["max_documents_per_day"] = 5
    go()
    assert calls["docs"] == []


def test_limit_and_dry_run(world):
    g, cfg, calls, go = world
    go(dry=True)
    assert g.data["Sheet1"] == [] and calls["docs"] == []
    go(limit=1)
    assert len(calls["docs"]) == 1


def test_one_failing_job_does_not_stop_the_run(world, monkeypatch):
    g, cfg, calls, go = world
    real = documents.make

    def sometimes(cfg_, llm, store, job, result, row):
        if job.company == "Acme":
            raise RuntimeError("boom")
        return real(cfg_, llm, store, job, result, row)
    monkeypatch.setattr(documents, "make", sometimes)
    run = go()
    assert [c for c, *_ in calls["docs"]] == ["Beta"] and any("boom" in p for p in run.problems)


def test_pro_limit_stops_cleanly_and_next_run_continues(world, monkeypatch):
    g, cfg, calls, go = world
    real = documents.make
    monkeypatch.setattr(documents, "make", lambda *a: (_ for _ in ()).throw(LimitReached("resets 18:00")))
    run = go()
    assert any("limit" in p for p in run.problems) and column(g, "Status") == ["New"] * 3
    monkeypatch.setattr(documents, "make", real)
    go()
    assert len(calls["docs"]) == 2


def test_unapproved_resumes_block_documents(world):
    g, cfg, calls, go = world
    cfg["resumes_approved"] = False
    assert any("resumes_approved" in p for p in go().problems) and calls["docs"] == []


def test_local_documents_are_uploaded_later_not_rewritten(world):
    g, cfg, calls, go = world
    go(local=True)
    assert len(calls["docs"]) == 2 and g.uploads == [] and g.data["Sheet1"] == []
    go()
    assert len(calls["docs"]) == 2 and len(g.uploads) == 6
    assert sorted(column(g, "Status")) == ["New", "Ready to Apply", "Ready to Apply"]
    assert '=HYPERLINK("https://drive.test/Beta_CoverLetter.pdf","Cover letter")' in column(g, "New Cover Letter Link")
    for name in ("Job Role", "Job Link", "Place", "About Company Role", "Date Found", "Region"):      # the rows must be complete
        assert all(column(g, name)), name
    before = [list(r) for r in g.data["Sheet1"]]
    go()
    assert g.data["Sheet1"] == before
