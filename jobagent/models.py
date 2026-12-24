"""The one data type every step shares."""
import hashlib
import html
import re
from dataclasses import dataclass, field

from bs4 import BeautifulSoup


def clean_html(text):
    """HTML (sometimes double-escaped) -> readable plain text."""
    text = html.unescape(html.unescape(text or ""))
    soup = BeautifulSoup(text, "html.parser")
    for tag in soup(["script", "style"]):
        tag.decompose()
    for tag in soup(["li"]):
        tag.insert(0, "- ")
    text = soup.get_text("\n") if "<" in text else text
    text = re.sub(r"[ \t\xa0]+", " ", text)
    return re.sub(r"\n\s*\n+", "\n", re.sub(r"- \n", "- ", text)).strip()


def norm(text):
    """Lowercase, drop gender markers, legal forms and punctuation, for comparing names."""
    text = (text or "").lower()
    text = re.sub(r"\((?:[a-z]{1,3}\s*[/|*]\s*)+[a-z*]{1,3}\)|\(all genders?\)|\(gn\)|\b[mwfdxi]/[mwfdxi]/[mwfdxi]\b", " ", text)
    text = re.sub(r"\b(gmbh|se|ag|co|kg|inc|ltd|limited|bv|sa|sas|ab|oy|group|holding)\b\.?", " ", text)
    return re.sub(r"[^a-z0-9äöüß]+", " ", text).strip()


@dataclass
class Job:
    source: str
    company: str
    title: str
    url: str
    location: str = ""
    description: str = ""
    remote: bool = False
    hybrid: bool = False
    posted: str = ""            # YYYY-MM-DD
    salary: str = ""            # exactly as written by the employer
    board: str = ""             # e.g. "greenhouse:acme", to re-check the job later
    # Filled by filters.py
    profile: str = ""
    tier: int = 9
    country: str = ""
    flags: list = field(default_factory=list)

    @property
    def job_id(self):
        """Stable across sources and runs: same company + title + place = same job."""
        key = "|".join([norm(self.company), norm(self.title), norm(self.location.split(",")[0])])
        return hashlib.sha1(key.encode()).hexdigest()[:10]
