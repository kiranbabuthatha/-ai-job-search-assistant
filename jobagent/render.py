"""Turn a resume (dict) into HTML and PDF. Chrome does the PDF printing."""
import html
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

import jinja2
import pymupdf
import yaml
from markupsafe import Markup

ROOT = Path(__file__).resolve().parent.parent
TPL = ROOT / "templates"
SCALE = 4  # see the .page comment in resume.html.j2
CHROMES = ["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", "/Applications/Chromium.app/Contents/MacOS/Chromium",
           "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge", "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
           "google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "microsoft-edge", "brave-browser"]


def chrome():
    """Any browser from the Chrome family can print the PDFs. CHROME_PATH in .env wins."""
    found = next((p for p in [os.environ.get("CHROME_PATH", "")] + CHROMES if p and shutil.which(p)), None)
    if not found:
        raise RuntimeError("No Chrome, Chromium, Edge or Brave found. Install one, or set CHROME_PATH in .env")
    return found


def signature(resume):
    """How you sign a letter. Set it in the resume file if it differs from the name."""
    return resume.get("signature") or resume["name"].title()


def contact_items(contact):
    """[(text, link or "")] in reading order, without empty parts."""
    link = lambda v: v if v.startswith("http") else ""
    return [(str(contact[k]), link(str(contact[k]))) for k in ("phone", "email", "linkedin", "website", "location") if contact.get(k)]


def md(text):
    """**bold** -> <strong>; everything else is escaped."""
    return Markup(re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", html.escape(text, quote=False)))


def _env():
    env = jinja2.Environment(loader=jinja2.FileSystemLoader(TPL), autoescape=True)
    env.filters["md"] = md
    env.filters["contact"] = contact_items
    return env


def resume_html(resume, layout_name="simple"):
    layout = yaml.safe_load((TPL / "layout.yaml").read_text()).get(layout_name)
    if not layout:                                          # the simple layout: no photo, any length, normal page breaks
        return _env().get_template("simple.html.j2").render(r=resume, fonts=(TPL / "fonts").as_uri())
    own = TPL / "assets/my_gem.path"
    page = _env().get_template("resume.html.j2").render(
        r=resume, l=layout, fonts=(TPL / "fonts").as_uri(),
        photo=(TPL / "assets/photo.jpg").as_uri(), gem=(own if own.exists() else TPL / "assets/gem.path").read_text().strip())
    head, tail = page.split("<body>", 1)
    grow = lambda text: re.sub(r"(-?[\d.]+)pt\b", lambda m: f"{float(m[1]) * SCALE:g}pt", text)
    # Body text could contain "10pt", so only touch style attributes there.
    return grow(head) + "<body>" + re.sub(r'style="[^"]*"', lambda m: grow(m[0]), tail)


def html_to_pdf(html_text, pdf_path):
    pdf_path = Path(pdf_path)
    pdf_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="cv_"))
    try:
        page = tmp / "doc.html"
        page.write_text(html_text, encoding="utf-8")
        subprocess.run([chrome(), "--headless=new", "--disable-gpu", "--no-first-run", f"--user-data-dir={tmp/'profile'}",
                        "--no-pdf-header-footer", "--allow-file-access-from-files",
                        f"--print-to-pdf={pdf_path}", page.as_uri()],
                       check=True, capture_output=True, timeout=60)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return pdf_path


def clean_title(title):
    """'Technical SEO Manager - fully remote within Europe (m/f/d)' -> 'Technical SEO Manager'"""
    title = re.sub(r"\s*\((?:[a-z]{1,3}\s*[/|*]\s*)+[a-z*]{1,3}\)|\s*\(all genders?\)", "", title, flags=re.I)
    return re.sub(r"\s+[-–|]\s+(fully |100% )?remote\b.*$", "", title, flags=re.I).strip()


def letter_html(resume, job, paragraphs, date_text):
    return _env().get_template("letter.html.j2").render(r=resume, fonts=(TPL / "fonts").as_uri(), date=date_text, company=job.company,
                                                        title=clean_title(job.title), paragraphs=paragraphs, signature=signature(resume))


def check_pdf(path, texts, pages, bottom=14, exact=True):
    """Does the PDF open, have the right page count, and show every word inside the page? exact=False: fewer pages are fine."""
    pdf, seen = pymupdf.open(path), []
    problems = [] if len(pdf) == pages or len(pdf) < pages and not exact else [f"{len(pdf)} pages instead of {pages}: the text is too long"]
    for n, page in enumerate(pdf, 1):
        words = page.get_text("words")
        seen += [w[4] for w in words if w[3] <= page.rect.height - bottom and w[2] <= page.rect.width - 10]
        if any(w[3] > page.rect.height - bottom for w in words):
            problems.append(f"page {n} is too full: the text is too long")
    squash = lambda t: re.sub(r"[\s*:-]", "", t)
    have = squash("".join(seen))
    missing = [t[:50] for t in texts if squash(t) not in have]
    if missing:
        problems.append(f"text missing or cut off in the PDF: {missing[:3]}")
    # Applicant tracking systems read the text in file order, so it must follow the visible order.
    raw, at = squash("".join(p.get_text("text", sort=False) for p in pdf)), 0
    for t in texts if not missing else []:
        found = raw.find(squash(t), at)
        if found < 0:
            problems.append(f"wrong reading order in the PDF at: {t[:50]}")
            break
        at = found
    return problems


def resume_texts(r):
    out = [r["name"], r["headline"], r["summary"]] + [i for g in r["skills"] for i in g["items"]]
    entry = lambda e: [e["org"], e["title"], e["dates"]] + e.get("bullets", [])
    out += [t for e in r["experience"] for t in entry(e)] + [a["text"] for a in r.get("achievements") or []]
    return out + [t for e in r["education"] for t in entry(e)] + [l["level"] for l in r["languages"]]
