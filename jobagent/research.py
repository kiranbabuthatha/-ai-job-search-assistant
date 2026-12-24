"""Company research: the model finds the official pages with web search, code downloads them, and only downloaded text is used as fact."""
from urllib.parse import urljoin, urlparse
from urllib.robotparser import RobotFileParser

from .http import HEADERS, get
from .models import clean_html, norm

SYSTEM = ("Find a company's official website with web search. Return the homepage and up to two pages of the same site that explain "
          "its products or the product area named. Official site only: no job boards, LinkedIn, Wikipedia or news. If unsure, return an empty list.")
SCHEMA = {"type": "object", "additionalProperties": False, "required": ["urls"], "properties": {"urls": {"type": "array", "items": {"type": "string"}}}}


def allowed(url):
    """Respect the site's robots.txt."""
    robots = RobotFileParser()
    try:
        robots.parse(get(urljoin(url, "/robots.txt"), tries=1, timeout=10).text.splitlines())
    except Exception:
        return True          # no robots.txt
    return robots.can_fetch(HEADERS["User-Agent"], url)


def company(llm, model, store, job):
    """[{url, text}], cached per company for all later jobs."""
    key = f"company:{norm(job.company)}"
    pages = store.get(key)
    if pages is None and not llm.can_search:
        return []                                           # the letter then uses only the job post
    if pages is None:
        pages, seen = [], set()
        found = llm.ask("company research", model, SYSTEM, f"Company: {job.company}\nProduct area: {job.title}", SCHEMA, web_search=True)["urls"]
        for url in found[:3]:
            if urlparse(url).scheme != "https" or url in seen or not allowed(url):
                continue
            seen.add(url)
            try:
                text = clean_html(get(url, tries=2).text)
            except Exception:
                continue
            lines = [l for l in dict.fromkeys(text.split("\n")) if len(l) > 40]
            if lines:
                pages.append({"url": url, "text": "\n".join(lines)[:2500]})
        if pages:
            store.put(key, pages)
    return pages
