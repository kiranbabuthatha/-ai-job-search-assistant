"""The career pages in your "Companies" tab.

Order: the company's public job feed if its page uses one, else the job links on the page itself, on its next pages and in the
site's own sitemap. Only jobs whose title fits a profile are opened, by links.read(), and each of them only once.
Pages that do not allow automated reading are left alone, and the tab says so.
"""
import gzip
import re
from dataclasses import dataclass, field
from urllib.parse import unquote, urljoin, urlsplit

import requests
from bs4 import BeautifulSoup

from ..http import HEADERS, get
from . import boards, links

PAGES, SITEMAPS = 5, 8                                      # at most, per company and check
JOB_PATH = re.compile(r"/(jobs?|careers?|positions?|vacanc\w+|openings?|stellen\w*|karriere|offers?|o)/[^?#]{4,}", re.I)
JOB_ID = re.compile(rf"{boards.UUID}|\d{{5,}}", re.I)
LANGUAGE = re.compile(r"/(en|de|fr|es|it|nl|pl|pt|sv|da)([-_][a-z]{2})?(?=/|$)", re.I)
NEXT = re.compile(r"^(next( page)?|weiter|nächste( seite)?|[›»>→])$", re.I)
MORE = re.compile(r"\b(load|show|view|see) more\b|\bnext\b|mehr (laden|anzeigen)|weitere (laden|anzeigen|stellen|jobs)|nächste", re.I)
STATED = re.compile(r"\b(\d{1,3}(?:[.,]\d{3})+|\d{1,5})\s+(?:open |offene |current )?(?:jobs?|positions?|results?|roles?|vacancies|stellen\w*|treffer)\b", re.I)
NO_BOARD = {"www", "api", "embed", "assets", "static", "js", "v1", "help", "support"}
NO_LIST = "No job list found on this page. Paste the link of the page that lists the open jobs"


@dataclass
class Look:
    """What one career page shows today."""
    jobs: list = field(default_factory=list)                # complete jobs, from a feed
    links: list = field(default_factory=list)               # job pages that still have to be read
    boards: list = field(default_factory=list)              # [(kind, name)] of the feeds that were read
    partial: bool = False                                   # the site has more jobs than could be read


def words(url):
    """'/en/jobs/123-senior-product-analyst' -> 'en jobs 123 senior product analyst'"""
    return re.sub(r"[\W_]+", " ", unquote(urlsplit(url).path)).strip()


def boards_in(page):
    """Hiring systems with a public feed that the page links to or embeds."""
    found = dict.fromkeys(boards.board_from_url(m[0]) for _, p in boards.URL_PATTERNS for m in re.finditer(p, page))
    return [b for b in found if b[1].lower() not in NO_BOARD][:3]


def job_links(page, base):
    """{address: [texts that may be its job title]} for every link on the page that looks like a job."""
    soup, out = BeautifulSoup(page, "html.parser"), {}
    for a in soup.find_all("a", href=True):
        url = urljoin(base, a["href"].strip()).split("#")[0]
        u = urlsplit(url)
        if u.scheme not in ("http", "https") or links.NEVER_OPEN.search(u.hostname or "") or not (JOB_PATH.search(u.path) or JOB_ID.search(url)):
            continue
        card = a.find_parent(["li", "article", "tr"])       # "Apply" buttons: the title stands next to them
        heads = [h.get_text(" ", strip=True) for part in (a, card) if part for h in part.find_all(re.compile("^h[1-6]$"))[:1]]
        out.setdefault(url, []).extend([*heads, *list(a.stripped_strings)[:1], a.get_text(" ", strip=True), a.get("aria-label") or "", a.get("title") or "", words(url)])
    return out


def next_page(page, base):
    for a in BeautifulSoup(page, "html.parser").find_all("a", href=True):
        if "next" in (a.get("rel") or []) or NEXT.match(a.get_text(" ", strip=True)) or re.search(r"\bnext\b|nächste", a.get("aria-label") or "", re.I):
            url = urljoin(base, a["href"])
            if urlsplit(url).hostname == urlsplit(base).hostname:
                return url
    return ""


def sitemap(url):
    """Every job address in the site's sitemap: the list it publishes for search engines."""
    u, found = urlsplit(url), set()
    site = f"{u.scheme}://{u.netloc}"
    robots = requests.get(f"{site}/robots.txt", headers=HEADERS, timeout=15)
    todo = re.findall(r"(?im)^sitemap:\s*(\S+)", robots.text if robots.ok else "") or [f"{site}/sitemap.xml"]
    for n in range(SITEMAPS):
        if n >= len(todo):
            break
        try:
            data = get(todo[n], tries=1).content
            text = (gzip.decompress(data) if data[:2] == b"\x1f\x8b" else data).decode("utf-8", "ignore")
        except (requests.RequestException, OSError, EOFError):
            continue
        listed = [x.strip().replace("&amp;", "&") for x in re.findall(r"<loc>\s*(?:<!\[CDATA\[)?([^<\]]+)", text)]
        if "<sitemapindex" in text[:2000]:                  # a list of sitemaps: the ones about jobs first
            todo += sorted(listed, key=lambda x: not re.search(r"job|career|karriere|stelle|position|vacanc", x, re.I))
        else:
            found |= {x for x in listed if JOB_PATH.search(urlsplit(x).path)}
    return found


def shows_only_part(page, seen, listed):
    """Is there a "load more" button without a sitemap to replace it, or does the page name a higher number of jobs than were seen?"""
    soup = BeautifulSoup(page, "html.parser")
    button = any(MORE.search(f"{b.get_text(' ', strip=True)} {b.get('aria-label') or ''}"[:60]) for b in soup.find_all("button"))
    stated = max((int(re.sub(r"\D", "", n)) for n in STATED.findall(soup.get_text(" "))), default=0)
    return button and not listed or stated > seen * 1.1


def one_language(urls):
    """The same job in several languages counts once, English first."""
    out = {}
    for url in sorted(urls, key=lambda x: (not re.search(r"/en([-_][a-z]{2})?(/|$)", x, re.I), x)):
        job_id = JOB_ID.search(url)
        out.setdefault(job_id[0].lower() if job_id else LANGUAGE.sub("", urlsplit(url).path).rstrip("/").lower(), url)
    return sorted(out.values())


def look(url, wanted):
    """The matching jobs behind one career page. Raises links.Answer when you need to do something."""
    def feed(found):
        out = Look()
        for b in found:
            try:
                out.jobs += boards.list_board(*b, wanted)
                out.boards.append(b)
            except requests.HTTPError as e:                 # an old address of the feed: read the page instead
                if e.response is None or e.response.status_code != 404:
                    raise
        return out if out.boards else None

    own = boards.board_from_url(url)
    if own:
        found = feed([own])
        if not found:
            raise links.Gone("This job board does not exist")
        return found
    base, page = links.open_page(url)
    first, found, more = "", {}, ""
    for n in range(PAGES):
        shown = links.rendered(base) or page                # many career pages fill their list only in a browser
        look_here = feed(boards_in(page + shown)) if n == 0 else None
        if look_here:
            return look_here
        first = first or shown
        here = job_links(page, base) | job_links(shown, base)
        more = next_page(shown, base)
        new = here.keys() - found.keys()
        found |= here
        if not more or not new or not links.allowed(more):
            break
        base, page = more, " "                              # not read twice: the browser shows it
    try:
        listed = sitemap(base)
    except requests.RequestException:
        listed = set()
    if not found and not listed:
        raise links.Answer(NO_LIST)
    match = {x for x, texts in found.items() if any(wanted(t) for t in texts if t)} | {x for x in listed if wanted(words(x))}
    seen = found.keys() if urlsplit(url).query else found.keys() | listed       # a link with a search shows only a part on purpose
    return Look(links=one_language(match), partial=shows_only_part(first, len(seen), listed))
