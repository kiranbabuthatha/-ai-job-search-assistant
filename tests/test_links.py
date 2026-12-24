"""Links you paste: which sites are opened, what is read, and what the Result column says. No network, no tokens."""
import json

import pytest
import requests
from test_pipeline import Drive, column, world  # noqa: F401 (world is a fixture)

from jobagent import filters, pipeline
from jobagent.config import ROOT, Config
from jobagent.models import Job
from jobagent.sources import boards, links

BODY = "You run experiments with SQL and Python for our product teams. " * 12


def answer(call):
    with pytest.raises(links.Answer) as e:
        call()
    return str(e.value)


class Page:
    is_redirect, headers = False, {}

    def __init__(self, text="", to=""):
        self.text, self.is_redirect, self.headers = text, bool(to), {"Location": to}


def test_links_are_cleaned():
    assert links.clean_url("Look: https://acme.com/jobs/7?utm_source=x&id=7&gclid=1#apply") == "https://acme.com/jobs/7?id=7"
    assert links.clean_url("https://www.linkedin.com/jobs/collections/recommended/?currentJobId=4012&trk=a") == "https://www.linkedin.com/jobs/view/4012/"
    assert links.clean_url("www.acme.com/job") == "https://www.acme.com/job" and links.clean_url("no link") == ""


@pytest.mark.parametrize("url", ["https://www.linkedin.com/jobs/view/1", "https://de.indeed.com/viewjob?jk=1", "https://www.stepstone.de/job/1", "https://lnkd.in/abc", "https://www.xing.com/jobs/1"])
def test_sites_that_forbid_it_are_never_opened(url, monkeypatch):
    monkeypatch.setattr(requests, "get", lambda *a, **k: pytest.fail("the site was opened"))
    assert answer(lambda: links.read(url, "", None)).startswith("Paste the job text")


def test_a_redirect_cannot_lead_to_a_forbidden_site(monkeypatch):
    opened = []
    monkeypatch.setattr(links, "allowed", lambda url: True)
    monkeypatch.setattr(links, "get", lambda url, **k: opened.append(url) or Page(to="https://www.linkedin.com/jobs/view/1"))
    assert "linkedin.com can't be read" in answer(lambda: links.read("https://short.io/a", "", None)) and opened == ["https://short.io/a"]


def test_robots_and_blocks_ask_for_the_text(monkeypatch):
    monkeypatch.setattr(links, "allowed", lambda url: False)
    assert "doesn't allow" in answer(lambda: links.read("https://acme.com/a", "", None))

    def refuse(code):
        r = requests.Response()
        r.status_code = code
        return lambda *a, **k: (_ for _ in ()).throw(requests.HTTPError("x", response=r))
    monkeypatch.setattr(links, "allowed", lambda url: True)
    monkeypatch.setattr(links, "get", refuse(403))
    assert "blocks" in answer(lambda: links.read("https://acme.com/a", "", None))
    monkeypatch.setattr(links, "get", refuse(404))
    assert "closed" in answer(lambda: links.read("https://acme.com/a", "", None))


def page_with(**more):
    d = {"@type": "JobPosting", "title": "Product Analyst", "hiringOrganization": {"name": "Acme"}, "datePosted": "2026-12-01T10:00", "description": f"<p>{BODY}</p>",
         "jobLocation": {"address": {"addressLocality": "Berlin", "addressCountry": "DE"}},
         "baseSalary": {"currency": "EUR", "value": {"minValue": 75000, "maxValue": 90000, "unitText": "YEAR"}}, **more}
    return f'<html><script type="application/ld+json">{json.dumps({"@graph": [{"@type": "WebPage"}, d]})}</script><body>x</body></html>'


def test_job_data_inside_a_company_page(monkeypatch):
    monkeypatch.setattr(links, "open_page", lambda url: (url, page_with()))
    j = links.read("https://acme.com/jobs/1", "", None)
    assert (j.company, j.title, j.location, j.salary, j.posted) == ("Acme", "Product Analyst", "Berlin, Germany", "75,000 - 90,000 EUR per year", "2026-12-01")
    monkeypatch.setattr(links, "open_page", lambda url: (url, page_with(validThrough="2026-01-31")))
    assert "2026-01-31" in answer(lambda: links.read("https://acme.com/jobs/1", "", None))


def test_facts_from_pasted_text_must_stand_in_the_text():
    text = f"Senior Product Analyst\nAcme · Berlin, Germany (Hybrid)\n{BODY}"
    f = {"is_job_post": True, "closed": False, "title": "Senior Product Analyst", "company": "Acme", "place": "Berlin, Germany, Paris", "work_mode": "hybrid", "salary": "€90,000"}
    j = links.read("https://www.linkedin.com/jobs/view/1", text, lambda *a: f)
    assert (j.company, j.location, j.salary, j.hybrid) == ("Acme", "Berlin, Germany", "", True)
    assert links.read("https://www.linkedin.com/jobs/view/1", text, lambda *a: {**f, "company": "Other Inc"}).company == "Company not stated"
    assert "single job" in answer(lambda: links.read("https://x.io/1", text, lambda *a: {**f, "is_job_post": False}))
    assert "too short" in answer(lambda: links.read("https://x.io/1", "short", None))


def test_feed_links_find_the_one_job(monkeypatch):
    seen = []
    monkeypatch.setattr(boards, "list_board", lambda kind, name, wanted, only="": seen.append((kind, name, only)) or [])
    uid = "12922a16-8d39-4690-bad1-0123456789ab"
    for url in (f"https://jobs.ashbyhq.com/Acme/{uid}/application", f"https://jobs.lever.co/acme/{uid}", "https://job-boards.greenhouse.io/acme/jobs/822",
                "https://acme.jobs.personio.de/job/274?language=en", "https://jobs.smartrecruiters.com/Acme/744000168168874-analyst"):
        assert answer(lambda: links.read(url, "", None)) == "This job is closed"
    assert seen == [("ashby", "Acme", uid), ("lever", "acme", uid), ("greenhouse", "acme", "822"), ("personio", "acme", "274"), ("smartrecruiters", "Acme", "744000168168874")]
    assert "list of jobs" in answer(lambda: links.read("https://jobs.lever.co/acme", "", None))
    seen.clear()
    links.from_feed("https://acme.com/careers?gh_jid=55", '<script src="https://boards.greenhouse.io/embed/job_board/js?for=acmeinc"></script>')
    assert seen == [("greenhouse", "acmeinc", "55")]


def test_your_links_are_never_dropped_only_noted():
    cfg = Config(ROOT / "config.example.yaml")
    cfg["filters"]["min_salary_eur"] = 70000
    j = filters.notes_only(Job("link", "Acme", "Marketing Data Lead", "u", "Berlin", "Fluent German required. Salary €50,000 per year"), cfg)
    assert j.profile and j.country == "Germany"
    assert j.flags[0] == "Title is outside your usual roles" and "Fluent German required" in j.flags and any(f.startswith("Salary below minimum") for f in j.flags)


# The whole way through the tab ---------------------------------------------------
@pytest.fixture
def tab(world, monkeypatch):  # noqa: F811
    g, cfg, calls, go = world

    def read(cell, text, ask, company=""):
        if "linkedin" in cell and not text:
            raise links.need_text("linkedin.com can't be read automatically.")
        if "down" in cell:
            raise requests.ConnectionError("down")
        company = cell.rsplit("/", 1)[1]
        return Job("link", company, "Product Analyst", cell, "Berlin, Germany", BODY)
    monkeypatch.setattr(pipeline.links, "read", read)
    monkeypatch.setattr(pipeline.Run, "fetch", lambda self: [])
    go()                                                     # makes the tabs
    paste = lambda *rows: g.data["Add Links"].extend([list(r) + [""] * (4 - len(r)) for r in rows])
    results = lambda: [r[2] for r in g.data["Add Links"][1:]]
    return g, cfg, calls, go, paste, results


def test_links_become_rows_and_get_a_result(tab):
    g, cfg, calls, go, paste, results = tab
    paste(["https://x.io/Acme"], ["https://x.io/Gamma"], ["https://linkedin.com/Delta"], ["https://x.io/Acme"], ["https://down.io/Echo"])
    go(limit=0)
    r = results()
    assert r[0] == "Added to your list, score 80" and r[1] == "Added to your list, score 40"      # below the threshold, but you chose it
    assert r[2].startswith("Paste the job text: linkedin.com") and r[3] == "Already in your list" and r[4].startswith("Waiting")
    assert sorted(column(g, "Job Role")) == ["Product Analyst\nAcme", "Product Analyst\nGamma"] and calls["docs"] == []
    rows = [list(x) for x in g.data["Sheet1"]]
    g.data["Add Links"][3][1] = BODY                          # you paste the text that was asked for
    go(limit=0)
    assert results()[2].startswith("Added") and len(g.data["Sheet1"]) == len(rows) + 1 and results()[:2] == r[:2]


def test_links_to_applied_skipped_and_deleted_jobs(tab):
    g, cfg, calls, go, paste, results = tab
    paste(["https://x.io/Acme"], ["https://x.io/Beta"], ["https://x.io/Zeta"])
    go(limit=0)
    row = {c: i + 2 for i, c in enumerate(x.split("\n")[1] for x in column(g, "Job Role"))}
    g.edit(row["Acme"], "Done", True)
    g.edit(row["Beta"], "Status", "Skipped")
    pipeline.JobSheet(g, cfg, None).tidy(wait=0)
    del g.data["Sheet1"][1]                                   # Zeta, deleted by you
    g.data["Add Links"][1:] = []
    paste(["https://x.io/Acme"], ["https://x.io/Beta"], ["https://x.io/Zeta"])
    go(limit=0)
    assert results() == ["Already applied, see the Applied tab", "You skipped this job before, see the Skipped tab", "Added to your list, score 80"]
    assert column(g, "Job Role") == ["Product Analyst\nZeta"]


def test_good_links_get_documents_in_the_next_full_run_but_not_in_the_quick_check(tab):
    g, cfg, calls, go, paste, results = tab
    paste(["https://x.io/Acme"], ["https://x.io/Gamma"])
    go(limit=0)
    assert calls["docs"] == []
    go()
    assert [c for c, *_ in calls["docs"]] == ["Acme"]         # Gamma scores below the threshold
    go()
    assert len(calls["docs"]) == 1


def test_a_page_that_stays_down_ends_with_a_request(tab):
    g, cfg, calls, go, paste, results = tab
    paste(["https://down.io/Echo"])
    for _ in range(5):
        go(limit=0)
    assert results()[0].startswith("Paste the job text")
