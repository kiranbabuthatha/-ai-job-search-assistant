"""Public job feeds that companies publish through their hiring software.

list_board(kind, name, wanted) returns open jobs whose title passes wanted(title).
Full descriptions are only fetched for those, to keep requests low.
With only=<job ID> it returns just that job, whatever its title (used for links you add).
"""
import re
import xml.etree.ElementTree as ET
from collections import Counter
from datetime import datetime, timezone

from ..http import get
from ..models import Job, clean_html


def _day(value):
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value / 1000, timezone.utc).date().isoformat()
    return (value or "")[:10]


def _pick(wanted, only, job_id, title):
    return str(job_id).lower() == only.lower() if only else wanted(title)


def greenhouse(name, wanted, only=""):
    base = f"https://boards-api.greenhouse.io/v1/boards/{name}"
    listed = [j for j in get(f"{base}/jobs").json()["jobs"] if _pick(wanted, only, j["id"], j["title"])]
    company = get(base).json().get("name", name) if listed else name
    out = []
    for j in listed:
        d = get(f"{base}/jobs/{j['id']}").json()
        loc = (d.get("location") or {}).get("name", "")
        out.append(Job("greenhouse", company, d["title"].strip(), d["absolute_url"], loc, clean_html(d.get("content")),
                       remote="remote" in loc.lower(), hybrid="hybrid" in loc.lower(),
                       posted=_day(d.get("first_published") or d.get("updated_at"))))
    return out


def lever(name, wanted, only=""):
    try:
        posts = get(f"https://api.lever.co/v0/postings/{name}?mode=json").json()
    except Exception:
        posts = get(f"https://api.eu.lever.co/v0/postings/{name}?mode=json").json()
    out = []
    for j in posts:
        if not _pick(wanted, only, j["id"], j["text"]):
            continue
        cat, pay = j.get("categories", {}), j.get("salaryRange") or {}
        text = "\n".join([j.get("descriptionPlain", "")] + [f"{x['text']}\n{clean_html(x['content'])}" for x in j.get("lists", [])]
                         + [j.get("additionalPlain", "")])
        salary = pay_text(pay, "interval")
        kind = j.get("workplaceType", "")
        out.append(Job("lever", name.replace("-", " ").title(), j["text"].strip(), j["hostedUrl"],
                       ", ".join(cat.get("allLocations") or [cat.get("location", "")]), text.strip(),
                       remote=kind == "remote", hybrid=kind == "hybrid", posted=_day(j.get("createdAt")), salary=salary))
    return out


def ashby(name, wanted, only=""):
    data = get(f"https://api.ashbyhq.com/posting-api/job-board/{name}?includeCompensation=true").json()
    out = []
    for j in data["jobs"]:
        if not (only or j.get("isListed", True)) or not _pick(wanted, only, j.get("id"), j["title"]):
            continue
        places = [j.get("location", "")] + [s.get("location", "") for s in j.get("secondaryLocations", [])]
        country = ((j.get("address") or {}).get("postalAddress") or {}).get("addressCountry", "")
        loc = ", ".join(dict.fromkeys(p for p in places + [country] if p))
        kind = (j.get("workplaceType") or "").lower()
        out.append(Job("ashby", name.replace("-", " ").title(), j["title"].strip(), j["jobUrl"], loc,
                       clean_html(j.get("descriptionHtml")), remote=kind == "remote" or bool(j.get("isRemote")) and kind != "hybrid",
                       hybrid=kind == "hybrid", posted=_day(j.get("publishedAt")),
                       salary=(j.get("compensation") or {}).get("compensationTierSummary") or ""))
    return out


def personio(name, wanted, only=""):
    feed = lambda lang: ET.fromstring(get(f"https://{name}.jobs.personio.de/xml{lang}").content).findall("position")
    positions, original = feed("?language=en"), None
    out = []
    for p in positions:
        t = lambda tag: (p.findtext(tag) or "").strip()
        if not _pick(wanted, only, t("id"), t("name")):
            continue
        if not any(clean_html(d.findtext("value")) for d in p.findall("jobDescriptions/jobDescription")):
            # No English version: use the posting's own language instead.
            original = original or {q.findtext("id"): q for q in feed("")}
            p = original.get(p.findtext("id"), p)
        offices = [t("office")] + [o.text or "" for o in p.findall("additionalOffices/office")]
        text = "\n".join(f"{(d.findtext('name') or '').strip()}\n{clean_html(d.findtext('value'))}" for d in p.findall("jobDescriptions/jobDescription"))
        loc = ", ".join(o for o in offices if o)
        out.append(Job("personio", t("subcompany") or name.replace("-", " ").title(), t("name"),
                       f"https://{name}.jobs.personio.de/job/{t('id')}?language=en", loc, text,
                       remote="remote" in (loc + t("name")).lower(), posted=_day(t("createdAt"))))
    return out


def smartrecruiters(name, wanted, only=""):
    base, listed, offset = f"https://api.smartrecruiters.com/v1/companies/{name}/postings", [], 0
    while True:
        page = get(f"{base}?limit=100&offset={offset}").json()
        listed += [j for j in page["content"] if _pick(wanted, only, j["id"], j["name"])]
        offset += 100
        if offset >= min(page["totalFound"], 2000):
            break
    out = []
    for j in listed:
        d = get(f"{base}/{j['id']}").json()
        loc, sections = d.get("location") or {}, (d.get("jobAd") or {}).get("sections") or {}
        text = "\n".join(f"{s.get('title', '')}\n{clean_html(s.get('text'))}" for s in sections.values() if s.get("text"))
        place = re.sub(r"(,\s*)+", ", ", loc.get("fullLocation") or "").replace("oder", "or") or ", ".join(x for x in [loc.get("city"), (loc.get("country") or "").upper()] if x)
        pay = d.get("compensation") or {}
        salary = pay_text(pay, "period")
        out.append(Job("smartrecruiters", d["company"]["name"], d["name"].strip(), d.get("postingUrl") or f"https://jobs.smartrecruiters.com/{name}/{j['id']}",
                       place, text, remote=bool(loc.get("remote")), hybrid=bool(loc.get("hybrid")), posted=_day(d.get("releasedDate")), salary=salary))
    return out


KINDS = {"greenhouse": greenhouse, "lever": lever, "ashby": ashby, "personio": personio, "smartrecruiters": smartrecruiters}

URL_PATTERNS = [
    ("greenhouse", r"(?:boards|job-boards)(?:\.eu)?\.greenhouse\.io/(?:embed/job_(?:board|app)(?:/js)?\?(?:[^\s\"'&]*&(?:amp;)?)*?for=)?([\w-]+)"),
    ("lever", r"jobs(?:\.eu)?\.lever\.co/([\w.-]+)"),
    ("ashby", r"jobs\.ashbyhq\.com/([\w.%-]+)"),
    ("personio", r"([\w-]+)\.jobs\.personio\.(?:de|com)"),
    ("smartrecruiters", r"(?:jobs|careers)\.smartrecruiters\.com/([\w-]+)"),
]


def board_from_url(url):
    """'https://jobs.lever.co/acme/123' -> ('lever', 'acme'), or None."""
    for kind, pattern in URL_PATTERNS:
        m = re.search(pattern, url or "")
        if m:
            return kind, m[1]
    return None


UUID = r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"
JOB_IDS = {"greenhouse": r"(?:/jobs/|[?&]gh_jid=|[?&]token=)(\d+)", "lever": f"/({UUID})", "ashby": f"/({UUID})",
           "personio": r"/job/(\d+)", "smartrecruiters": r"/(\d{9,})"}


def job_id_in(kind, url):
    m = re.search(JOB_IDS[kind], url, re.I)
    return m[1] if m else ""


def pay_text(pay, period_key):
    """The feed's own numbers, currency and period, only made readable: '70,000 - 85,000 EUR per year'."""
    if not pay.get("min") or not pay.get("max"):
        return ""
    period = str(pay.get(period_key) or "")
    period = next((f"per {p}" for p in ("year", "month", "week", "day", "hour") if p in period.lower()), period)
    low, high = (f"{float(pay[k]):,.0f}" for k in ("min", "max"))
    return f"{low} - {high} {pay.get('currency') or ''} {period}".strip()


def real_name(slug, text):
    """Some feeds only give the web address name ('sampletravel'). Use the spelling the company uses in its own post."""
    letters = [re.escape(c) for c in slug if c.isalnum()]
    found = Counter(re.findall(r"(?<!\w)" + r"[ .&-]?".join(letters) + r"(?!\w|\.\w)", text, re.I))
    found = {w: n for w, n in found.items() if w != w.lower()}
    return max(found, key=found.get) if found else slug.replace("-", " ").title()


def list_board(kind, name, wanted, only=""):
    jobs = KINDS[kind](name, wanted, only)
    for j in jobs:
        j.board = f"{kind}:{name}"
        if kind in ("ashby", "lever") or (kind == "personio" and j.company == name.replace("-", " ").title()):
            j.company = real_name(name, j.description)
    return jobs
