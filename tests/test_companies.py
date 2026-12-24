"""The Companies tab: what is found on a career page, and what the Result column says. No network, no browser, no tokens."""
import gzip

import pytest
import requests
from test_links import BODY, Page, page_with
from test_pipeline import column, world  # noqa: F401 (world is a fixture)

from jobagent import pipeline
from jobagent.models import Job
from jobagent.sheet import COMPANY_COLUMNS
from jobagent.sources import boards, careers, links

ANALYST = lambda title: "analyst" in title.lower()          # noqa: E731


@pytest.fixture
def web(monkeypatch):
    """A small internet: {address: page}. rendered[...] is what a browser would show."""
    pages, shown, opened = {}, {}, []

    def fetch(url, **k):
        opened.append(url)
        if url not in pages:
            r = requests.Response()
            r.status_code = 404
            raise requests.HTTPError("404", response=r)
        page = Page(pages[url] if isinstance(pages[url], str) else "")
        page.content = pages[url].encode() if isinstance(pages[url], str) else pages[url]
        return page

    def robots(url, **k):
        r = requests.Response()
        r.status_code, r._content = 200, pages.get(url, "").encode()
        return r
    monkeypatch.setattr(links, "get", fetch)
    monkeypatch.setattr(careers, "get", fetch)
    monkeypatch.setattr(requests, "get", robots)
    monkeypatch.setattr(links, "rendered", lambda url: opened.append(f"browser {url}") or shown.get(url, ""))
    return pages, shown, opened


def test_a_page_that_embeds_a_public_feed_uses_the_feed(web, monkeypatch):
    pages, shown, opened = web
    pages["https://acme.com/careers"] = '<script src="https://boards.greenhouse.io/embed/job_board/js?for=acmeinc"></script><a href="https://www.jobs.personio.de/">Personio</a>'
    monkeypatch.setattr(boards, "list_board", lambda kind, name, wanted, only="": [Job(kind, name, "Product Analyst", "u")])
    found = careers.look("https://acme.com/careers", ANALYST)
    assert found.boards == [("greenhouse", "acmeinc")] and [j.company for j in found.jobs] == ["acmeinc"]
    assert careers.look("https://jobs.lever.co/acme", ANALYST).boards == [("lever", "acme")]


def test_jobs_are_found_on_the_page_the_next_page_and_in_the_sitemap(web):
    pages, shown, opened = web
    pages["https://acme.com/jobs"] = "<div id=app></div>"
    shown["https://acme.com/jobs"] = """<li><h3>Product Analyst</h3><a href="/jobs/10001">Apply</a></li><a href="/jobs/10002-designer">Designer</a>
        <a href="https://www.linkedin.com/jobs/analyst-10009">Analyst</a><a href="mailto:x@acme.com">Analyst</a><a href="/blog/analyst">Analyst</a><a rel="next" href="?page=2">2</a>"""
    shown["https://acme.com/jobs?page=2"] = '<a href="/en/jobs/10003-senior-analyst">Senior role</a><a href="/de/jobs/10003-senior-analyst">Senior role</a>'
    pages["https://acme.com/robots.txt"] = "User-agent: *\nAllow: /\nSitemap: https://acme.com/index.xml"
    pages["https://acme.com/index.xml"] = "<sitemapindex><loc>https://acme.com/shop.xml</loc><loc>https://acme.com/jobs.xml.gz</loc></sitemapindex>"
    pages["https://acme.com/jobs.xml.gz"] = gzip.compress(b"<urlset><loc>https://acme.com/jobs/10004-data%2Fanalyst</loc><loc>https://acme.com/shoes/analyst</loc></urlset>")
    found = careers.look("https://acme.com/jobs", ANALYST)
    assert found.links == ["https://acme.com/en/jobs/10003-senior-analyst", "https://acme.com/jobs/10001", "https://acme.com/jobs/10004-data%2Fanalyst"]
    assert not found.partial


def test_an_incomplete_list_is_never_called_complete(web):
    pages, shown, _ = web
    pages["https://acme.com/jobs"] = '<a href="/jobs/10001-designer">Designer</a><button>Load more</button>'
    assert careers.look("https://acme.com/jobs", ANALYST).partial
    pages["https://acme.com/jobs"] = '<h1>1,250 open positions</h1><a href="/jobs/10001-designer">Designer</a>'
    assert careers.look("https://acme.com/jobs", ANALYST).partial
    pages["https://acme.com/jobs"] = '<h1>1 open position</h1><a href="/jobs/10001-designer">Designer</a>'
    assert not careers.look("https://acme.com/jobs", ANALYST).partial
    pages["https://acme.com/jobs"] = "<h1>Our values</h1>"
    with pytest.raises(links.Answer, match="No job list"):
        careers.look("https://acme.com/jobs", ANALYST)


def test_a_page_that_forbids_reading_is_not_opened_in_the_browser_either(web, monkeypatch):
    pages, shown, opened = web
    pages["https://acme.com/robots.txt"] = "User-agent: *\nDisallow: /"
    pages["https://acme.com/jobs"] = "<a href='/jobs/10001-analyst'>Analyst</a>"
    with pytest.raises(links.Answer) as e:
        careers.look("https://acme.com/jobs", ANALYST)
    assert "doesn't allow" in e.value.why and opened == []
    with pytest.raises(links.Answer):
        careers.look("https://www.linkedin.com/company/acme/jobs", ANALYST)
    assert opened == []


def test_a_busy_site_is_tried_later_and_a_block_is_final(web, monkeypatch):
    def refuse(code):
        r = requests.Response()
        r.status_code = code
        return lambda *a, **k: (_ for _ in ()).throw(requests.HTTPError("x", response=r))
    monkeypatch.setattr(links, "get", refuse(429))
    with pytest.raises(requests.HTTPError):
        careers.look("https://acme.com/jobs", ANALYST)
    monkeypatch.setattr(links, "get", refuse(403))
    with pytest.raises(links.Answer, match="blocks"):
        careers.look("https://acme.com/jobs", ANALYST)
    assert web[2] == []


def test_a_job_page_that_needs_a_browser_and_names_no_company(web):
    pages, shown, _ = web
    pages["https://acme.com/jobs/1"], shown["https://acme.com/jobs/1"] = "<div id=app></div>", page_with(hiringOrganization={})
    assert links.read("https://acme.com/jobs/1", "", None, "Acme").company == "Acme"


def test_title_and_place_in_the_page_header_are_read(web):
    pages, _, _ = web
    pages["https://acme.com/jobs/1"] = f"<nav>Menu</nav><header>Logo</header><header><h1>Product Analyst</h1><p>Germany - Berlin</p></header><main>{BODY * 2}</main>"
    seen = []
    ask = lambda system, prompt, schema: seen.append(prompt) or {"is_job_post": True, "closed": False, "title": "Product Analyst", "company": "", "place": "Germany - Berlin",  # noqa: E731
                                                                 "work_mode": "not stated", "salary": ""}
    job = links.read("https://acme.com/jobs/1", "", ask, "Acme")
    assert (job.title, job.company, job.location) == ("Product Analyst", "Acme", "Germany - Berlin") and "Menu" not in seen[0] and "Logo" not in seen[0]
    pages["https://acme.com/jobs/2"] = page_with(jobLocation={"address": {"addressLocality": "Hamburg or Berlin, Germany", "addressCountry": "DE"}})
    assert links.read("https://acme.com/jobs/2", "", None).location == "Hamburg or Berlin, Germany"


# The whole way through the tab ---------------------------------------------------
@pytest.fixture
def tab(world, monkeypatch):  # noqa: F811
    g, cfg, calls, go = world
    site, reads = {}, []

    def look(url, wanted):
        if "down" in url:
            raise requests.ConnectionError("down")
        if "blocked" in url:
            raise links.need_text("this site blocks automated reading.")
        return careers.Look(links=[u for u in site.get(url, []) if wanted(careers.words(u))])

    def read(url, text, ask, company=""):
        reads.append(url)
        place = "New York, USA" if "usa" in url else "Berlin, Germany"
        return Job("link", company, careers.words(url).split(" ", 1)[1].title(), url, place, BODY)
    monkeypatch.setattr(pipeline.careers, "look", look)
    monkeypatch.setattr(pipeline.links, "read", read)
    monkeypatch.setattr(pipeline.Run, "fetch", lambda self: [])
    go()                                                    # makes the tabs
    rows = lambda *r: g.data["Companies"].extend([list(x) + [""] * (5 - len(x)) for x in r])
    result = lambda n=1: g.data["Companies"][n][2]
    return g, calls, go, site, reads, rows, result


def test_companies_are_searched_and_every_job_is_explained(tab):
    g, calls, go, site, reads, rows, result = tab
    assert g.data["Companies"] == [COMPANY_COLUMNS]
    site["https://acme.com/jobs"] = ["https://acme.com/jobs/product-analyst", "https://acme.com/jobs/designer", "https://acme.com/jobs/product-analyst-usa"]
    site["https://gamma.com/jobs"] = ["https://gamma.com/jobs/product-analyst"]
    rows(["Acme", "https://acme.com/jobs"], ["Gamma", "https://gamma.com/jobs"], ["Empty", "https://empty.com/jobs"], ["NoLink", ""],
         ["Blocked", "https://blocked.com"], ["Down", "https://down.com"])
    go()
    assert column(g, "Job Role") == ["Product Analyst\nAcme"] and [c for c, *_ in calls["docs"]] == ["Acme"]
    assert result(1) == "2 matching jobs open\n• Product Analyst: in your list\n• Product Analyst Usa: not added, outside your countries: New York, USA"
    assert result(2) == "1 matching job open\n• Product Analyst: not added, score 40 is below 70"
    assert result(3) == "No matching jobs open right now" and result(4).startswith("Paste the link")
    assert result(5) == "Can't read this page: this site blocks automated reading. Paste the link of the company's own job board, or check it yourself"
    assert result(6).startswith("Waiting") and all(r[3] for r in g.data["Companies"][1:])
    assert g.data["Companies"][1][4] and not g.data["Companies"][3][4]


def test_every_run_checks_again_and_reads_only_new_job_pages(tab):
    g, calls, go, site, reads, rows, result = tab
    site["https://acme.com/jobs"] = ["https://acme.com/jobs/product-analyst"]
    rows(["Acme", "https://acme.com/jobs"])
    go()
    go()
    assert len(reads) == 1 and len(column(g, "Job Role")) == 1
    site["https://acme.com/jobs"].append("https://acme.com/jobs/technical-seo-manager")      # the page was updated
    go()
    assert len(reads) == 2 and sorted(column(g, "Job Role")) == ["Product Analyst\nAcme", "Technical Seo Manager\nAcme"] and result().startswith("2 matching")
    site["https://acme.com/jobs"].clear()                                                    # both jobs were closed
    go()
    assert result() == "No matching jobs open right now" and len(column(g, "Job Role")) == 2
    assert g.data["Companies"][1][4]
    n = column(g, "Job Role").index("Product Analyst\nAcme") + 2
    g.edit(n, "Done", True)
    site["https://acme.com/jobs"].append("https://acme.com/jobs/product-analyst")
    go()
    assert result() == "1 matching job open\n• Product Analyst: already applied"


def test_the_quick_check_reads_only_new_and_changed_links_and_writes_no_documents(tab):
    g, calls, go, site, reads, rows, result = tab
    site["https://acme.com/jobs"], site["https://acme.com/careers"] = ["https://acme.com/jobs/product-analyst"], ["https://acme.com/jobs/technical-seo-manager"]
    rows(["Acme", "https://acme.com/jobs"])
    run = pipeline.Run(*_config_and_store(go))
    run.links_only()
    assert result().endswith("in your list") and calls["docs"] == []
    site["https://acme.com/jobs"].append("https://acme.com/jobs/product-data-analyst")
    pipeline.Run(run.cfg, run.store).links_only()
    assert len(reads) == 1, "an unchanged row waits for the next full run"
    g.data["Companies"][1][1] = "https://acme.com/careers"                                   # you changed the link
    pipeline.Run(run.cfg, run.store).links_only()
    assert result() == "1 matching job open\n• Technical Seo Manager: in your list" and calls["docs"] == []


def _config_and_store(go):
    run = go(limit=0)
    return run.cfg, run.store


def test_a_dead_link_ends_with_a_clear_answer(tab):
    g, calls, go, site, reads, rows, result = tab
    rows(["Down", "https://down.com"])
    for _ in range(5):
        go()
    assert result().startswith("Can't open this page")


def test_your_own_tab_with_that_name_is_left_alone(tab):
    g, calls, go, site, reads, rows, result = tab
    g.data["Companies"][:] = [["My list"], ["Acme", "https://acme.com/jobs"]]
    run = go()
    assert g.data["Companies"] == [["My list"], ["Acme", "https://acme.com/jobs"]] and any("Companies tab" in p for p in run.problems)


def test_only_the_new_tab_gets_the_design(tab):
    g, calls, go, site, reads, rows, result = tab
    cfg, store = _config_and_store(go)
    done = store.get("sheet_design")
    del done["rules"]["Companies"]                          # as after the update from an older version
    store.put("sheet_design", done)
    sent, real = [], g.batch
    g.batch = lambda i, req: sent.extend(r for r in req if "addFilterView" not in r) or real(i, req)      # the stand-in forgets filter views
    pipeline.JobSheet(g, cfg, store).prepare()
    number = list(g.data).index("Companies")
    assert sent and all(f"'sheetId': {number}" in str(r) for r in sent)
    sent.clear()
    pipeline.JobSheet(g, cfg, store).prepare()
    assert sent == []
