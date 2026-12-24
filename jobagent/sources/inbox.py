"""Jobs you add yourself: links in inbox/urls.txt, or whole posts saved as inbox/*.txt."""
from datetime import date

from ..config import ROOT
from ..models import Job
from . import boards


def fetch(wanted, folder=ROOT / "inbox"):
    jobs, problems = [], []
    links = folder / "urls.txt"
    for url in links.read_text().splitlines() if links.exists() else []:
        url = url.strip()
        if not url or url.startswith("#"):
            continue
        board = boards.board_from_url(url)
        if not board:
            problems.append(f"inbox: this site cannot be read automatically, save the job text as a file instead: {url}")
            continue
        try:
            found = [j for j in boards.list_board(*board, lambda t: True if wanted(t) else False) if any(p in j.url for p in url.split("?")[0].rstrip("/").split("/")[-1:])]
            jobs += found
            if not found:
                problems.append(f"inbox: job is closed or its title matches no profile: {url}")
        except Exception as e:
            problems.append(f"inbox: {url} failed: {str(e)[:100]}")
    for f in sorted(folder.glob("*.txt")):
        if f.name == "urls.txt":
            continue
        lines = f.read_text(encoding="utf-8").splitlines()
        if len(lines) < 6:
            problems.append(f"inbox: {f.name} needs company, title, place, link and then the description")
            continue
        company, title, place, url = (x.strip() for x in lines[:4])
        if not wanted(title):
            problems.append(f"inbox: title in {f.name} matches no profile: {title}")
            continue
        jobs.append(Job("inbox", company, title, url, place, "\n".join(lines[4:]).strip(), remote="remote" in place.lower(), posted=date.today().isoformat()))
    return jobs, problems
