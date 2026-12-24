"""One job from its link: links you pasted into the "Add Links" tab, and job pages found by careers.py.

Order: the company's public job feed, then the job data inside the page, then the text of the page.
Sites that do not allow automated reading are never opened: you paste the job text instead.
"""
import json
import re
import subprocess
import tempfile
from datetime import date
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit
from urllib.robotparser import RobotFileParser

import requests
from bs4 import BeautifulSoup

from ..filters import countries_in
from ..http import HEADERS, get
from ..models import Job, clean_html
from ..render import chrome
from . import boards

NEVER_OPEN = re.compile(r"(^|\.)(linkedin|indeed|stepstone|glassdoor|xing|monster|arbeitsagentur)\.[a-z.]+$|(^|\.)lnkd\.in$", re.I)
TRACKING = re.compile(r"^(utm_\w+|trk\w*|refid|trackingid|gclid|fbclid|lipi|ebp|eBP)$", re.I)
PASTE = "Paste the job text"
HOW = "Double-click the Job Text cell first, then paste."
NO_COMPANY = "Company not stated"

READ = """You read one job post and copy facts from it. Copy the exact words of the post, never guess.
Leave a field empty if the post does not state it. company is the employer, not the job site.
is_job_post is false for a list of jobs, a login page or anything that is not one single job.
closed is true only if the text says the job is no longer open."""
READ_SCHEMA = {"type": "object", "additionalProperties": False,
               "required": ["is_job_post", "closed", "title", "company", "place", "work_mode", "salary"],
               "properties": {"is_job_post": {"type": "boolean"}, "closed": {"type": "boolean"}, "title": {"type": "string"},
                              "company": {"type": "string"}, "place": {"type": "string", "description": "City and country as written"},
                              "work_mode": {"type": "string", "enum": ["remote", "hybrid", "on site", "not stated"]},
                              "salary": {"type": "string", "description": "Pay exactly as written, else empty"}}}


class Answer(Exception):
    """A final answer for the Result column. Any other error means: try again later."""
    why = ""                                                # set if the page cannot be read: the reason alone


class Gone(Answer):
    """The address does not exist (any more)."""


def need_text(why):
    a = Answer(f"{PASTE}: {why} {HOW}")
    a.why = why
    return a


def clean_url(url):
    """The first web address in the cell, without tracking parts."""
    m = re.search(r"https?://[^\s\"<>]+", url or "") or re.search(r"\bwww\.[^\s\"<>]+", url or "")
    if not m:
        return ""
    u = urlsplit(m[0] if m[0].startswith("http") else "https://" + m[0])
    query = parse_qsl(u.query)
    current = dict(query).get("currentJobId", "")
    if "linkedin." in u.netloc and (current.isdigit() or "/jobs/view/" in u.path):
        return f"https://www.linkedin.com/jobs/view/{current}/" if current.isdigit() else f"https://www.linkedin.com{u.path}"
    return urlunsplit((u.scheme, u.netloc, u.path, urlencode([(k, v) for k, v in query if not TRACKING.match(k)]), ""))


def allowed(url):
    u = urlsplit(url)
    r = requests.get(f"{u.scheme}://{u.netloc}/robots.txt", headers=HEADERS, timeout=15)
    if r.status_code >= 400:
        return True
    robots = RobotFileParser()
    robots.parse(r.text.splitlines())
    return robots.can_fetch(HEADERS["User-Agent"], url)


def open_page(url):
    """The page as text. Every redirect is checked too, so a short link cannot lead to a site we must not open."""
    for _ in range(6):
        host = urlsplit(url).hostname or ""
        if NEVER_OPEN.search(host):
            raise need_text(f"{host.removeprefix('www.')} can't be read automatically.")
        if not allowed(url):
            raise need_text("this site doesn't allow automated reading.")
        try:
            r = get(url, allow_redirects=False)
        except requests.HTTPError as e:
            if e.response is not None and e.response.status_code in (404, 410):
                raise Gone("This job is closed, or the page no longer exists")
            if e.response is not None and e.response.status_code != 429 and (400 <= e.response.status_code < 500 or e.response.status_code == 999):
                raise need_text("this site blocks automated reading.")
            raise
        if not r.is_redirect:
            return url, r.text
        url = urljoin(url, r.headers["Location"])
    raise need_text("this link redirects too many times.")


def rendered(url):
    """The page as a browser shows it, for pages that fill in their text with JavaScript. Empty if that does not work.
    Only for addresses that open_page() or allowed() accepted before, and with the same honest name."""
    with tempfile.TemporaryDirectory(prefix="page_", ignore_cleanup_errors=True) as profile:
        try:
            return subprocess.run([chrome(), "--headless=new", "--disable-gpu", "--no-first-run", "--mute-audio", f"--user-data-dir={profile}", f"--user-agent={HEADERS['User-Agent']}",
                                   "--virtual-time-budget=12000", "--timeout=20000", "--dump-dom", url], capture_output=True, timeout=40).stdout.decode("utf-8", "ignore")
        except (RuntimeError, OSError, subprocess.TimeoutExpired):
            return ""


def from_feed(url, page=""):
    """(True, job or None) if the link belongs to a hiring system with a public feed. page: a company page that embeds one."""
    board = boards.board_from_url(url)
    if not board and "gh_jid=" in url:                       # Greenhouse job shown inside the company's own site
        embeds = [boards.board_from_url(f"https://boards.{m}") for m in re.findall(r"greenhouse\.io/[^\s\"'<>]+", page)]
        board = next((b for b in embeds if b and b[1] not in ("embed", "v1")), None)
    if not board:
        return False, None
    job_id = boards.job_id_in(board[0], url)
    if not job_id:
        raise Answer("This is a list of jobs. Paste the link of one job")
    try:
        found = boards.list_board(*board, lambda title: True, only=job_id)
    except requests.HTTPError as e:
        if e.response is not None and e.response.status_code == 404:
            return True, None
        raise
    return True, found[0] if found else None


def posting(soup):
    """The page's own machine-readable job data (schema.org JobPosting), if it describes exactly one job."""
    found = []
    for tag in soup.find_all("script", type="application/ld+json"):
        try:
            todo = [json.loads(tag.string or "", strict=False)]
        except ValueError:
            continue
        while todo:
            d = todo.pop()
            if isinstance(d, list):
                todo += d
            elif isinstance(d, dict):
                kind = d.get("@type")
                if "JobPosting" in (kind if isinstance(kind, list) else [kind]):
                    found.append(d)
                todo += [d["@graph"]] if "@graph" in d else []
    return found[0] if len(found) == 1 else None


def _places(d):
    out = []
    for key in ("jobLocation", "applicantLocationRequirements"):
        value = d.get(key) or []
        for x in value if isinstance(value, list) else [value]:
            a = x.get("address") if isinstance(x, dict) and x.get("address") else x
            if isinstance(a, dict):
                country = a.get("addressCountry") or (a.get("name") if key != "jobLocation" else "")
                country = country.get("name", "") if isinstance(country, dict) else country or ""
                country = (countries_in(country) or [country])[0] if len(country) == 2 else country
                town = str(a.get("addressLocality") or "").strip()
                a = town if country and str(country).strip().lower() in town.lower() else ", ".join(str(p).strip() for p in (town, country) if p)
            out += [str(a)] if a else []
        if out:
            break
    return ", ".join(dict.fromkeys(out))


def _pay(d):
    pay = d.get("baseSalary")
    value = pay.get("value") if isinstance(pay, dict) else None
    if not isinstance(value, dict):
        return ""
    low, high = value.get("minValue") or value.get("value"), value.get("maxValue") or value.get("value")
    try:
        text = boards.pay_text({"min": low, "max": high, "currency": pay.get("currency") or value.get("currency"), "period": value.get("unitText")}, "period")
    except (TypeError, ValueError):
        return ""
    return text.split(" - ", 1)[1] if low == high and " - " in text else text


def from_data(d, url):
    org = d.get("hiringOrganization")
    company = (org.get("name") if isinstance(org, dict) else org) or ""
    ends, posted = str(d.get("validThrough") or "")[:10], str(d.get("datePosted") or "")[:10]
    is_day = lambda t: re.fullmatch(r"\d{4}-[01]\d-[0-3]\d", t)
    if is_day(ends) and ends < date.today().isoformat():
        raise Answer(f"{PASTE} if this job is still open: its closing date was {ends}. {HOW}")
    remote = "TELECOMMUTE" in str(d.get("jobLocationType") or "").upper()
    place = _places(d)
    return Job("link", str(company).strip(), clean_html(str(d.get("title") or "")).strip(), url, place or ("Remote" if remote else ""),
               clean_html(str(d.get("description") or "")), remote=remote or "remote" in place.lower(), posted=posted if is_day(posted) else "", salary=_pay(d))


def from_text(text, url, ask):
    """The model finds the facts, code checks that each one really stands in the text."""
    f = ask(READ, f"<data>\n{text[:14000]}\n</data>", READ_SCHEMA)
    if not f["is_job_post"]:
        raise Answer("This doesn't look like one single job. Paste the link of the job itself")
    if f["closed"]:
        raise Answer("This job is closed")
    flat = lambda t: re.sub(r"\W+", " ", t.lower()).strip()
    there = lambda t: bool(flat(t)) and f" {flat(t)} " in f" {flat(text)} "
    if not there(f["title"]):
        raise need_text("the job title wasn't found.")
    place = ", ".join(p.strip() for p in f["place"].split(",") if there(p))
    return Job("link", f["company"].strip() if there(f["company"]) else NO_COMPANY, f["title"].strip(), url,
               place or ("Remote" if f["work_mode"] == "remote" else ""), text, remote=f["work_mode"] == "remote",
               hybrid=f["work_mode"] == "hybrid", salary=f["salary"].strip() if there(f["salary"]) else "")


def from_page(page, url, company):
    """(job, "") if the page describes one job in machine-readable form, else (None, the text of the page)."""
    soup = BeautifulSoup(page, "html.parser")
    data = posting(soup)
    if data:
        job = from_data(data, url)
        job.company = job.company or company
        if job.title and job.company and len(job.description) > 300:
            return job, ""
    for tag in soup(["script", "style", "nav", "footer", "noscript", "form"]):
        tag.decompose()
    top = next((clean_html(str(h)) for h in soup.find_all("header") if h.find("h1")), "")      # title and place often stand here
    for tag in soup("header"):
        tag.decompose()
    return None, f"{top}\n{clean_html(str(soup.find('main') or soup.body or soup))}".strip()


def read(cell, text, ask, company=""):
    """The job behind one link. Raises Answer when you need to do something. company: its name, if the page does not state it."""
    url, text = clean_url(cell), text.strip()
    if not url:
        raise Answer("No web address found in this row")
    is_feed, job = from_feed(url)
    if job:
        return job
    if text:
        if len(text) < 300:
            raise need_text("the text is too short to be the whole post.")
        return from_text(text, url, ask)
    if is_feed:
        raise Answer("This job is closed")
    final, page = open_page(url)
    is_feed, job = from_feed(final, page)
    if job:
        return job
    job, text = from_page(page, url, company)
    if not job and len(text) < 600:
        job, text = from_page(rendered(final), url, company)
    if job:
        return job
    if len(text) < 600:
        raise need_text("the page shows too little text.")
    job = from_text(text, url, ask)
    if company and job.company == NO_COMPANY:
        job.company = company
    return job
