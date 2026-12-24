"""First steps for a new user: create the settings, import a resume, and check that everything works."""
import re
import shutil
import subprocess

import pymupdf
import yaml

from . import render
from .config import ROOT
from .google_api import Google, SetupNeeded
from .llm import LLM, LLMError, LimitReached

FOLDERS = ("data", "output", "secrets", "inbox")

IMPORT = """You copy a resume into a fixed structure. Copy every sentence, number, name and date word for word. Never correct, shorten, translate or add anything.
Leave a field empty if the resume does not state it. Put every bullet point into the bullets of its own job, in the original order.
headline: the line under the name, else the current job title. achievements: only if the resume has such a section, otherwise an empty list.
Mark words that are bold in the original with **double asterisks** only if the text already shows them that way."""
TEXT = {"type": "string"}
LIST = {"type": "array", "items": TEXT}


def _object(**parts):
    return {"type": "object", "additionalProperties": False, "required": list(parts), "properties": parts}


ENTRY = dict(org={**TEXT, "description": "Employer or school"}, place=TEXT, title={**TEXT, "description": "Job title or degree"}, dates=TEXT)
RESUME = _object(name=TEXT, headline=TEXT, contact=_object(phone=TEXT, email=TEXT, linkedin=TEXT, website=TEXT, location=TEXT), summary=TEXT,
                 skills={"type": "array", "items": _object(title=TEXT, items=LIST)}, experience={"type": "array", "items": _object(**ENTRY, bullets=LIST)},
                 achievements={"type": "array", "items": _object(title=TEXT, text=TEXT)}, education={"type": "array", "items": _object(**ENTRY)},
                 languages={"type": "array", "items": _object(name=TEXT, level=TEXT)})


def init():
    """Create the private files. Never overwrites anything."""
    for name in FOLDERS:
        (ROOT / name).mkdir(exist_ok=True)
    for example, own in (("config.example.yaml", "config.yaml"), (".env.example", ".env")):
        if (ROOT / own).exists():
            print(f"kept     {own} (already there)")
        else:
            shutil.copy(ROOT / example, ROOT / own)
            print(f"created  {own}")
    if (ROOT / ".git").exists():                            # refuse commits that contain personal data
        subprocess.run(["git", "config", "core.hooksPath", ".githooks"], cwd=ROOT)
    print("\nNext: open config.yaml, choose your language model and fill in the part 'candidate'.\n"
          "Then import your resume: python run.py --import-resume your_cv.pdf")


def read_file(path):
    if path.suffix.lower() == ".pdf":
        return "\n".join(p.get_text("text", sort=True) for p in pymupdf.open(path))
    if path.suffix.lower() == ".docx":
        from docx import Document
        d = Document(path)
        return "\n".join([p.text for p in d.paragraphs] + [c.text for t in d.tables for r in t.rows for c in r.cells])
    return path.read_text()


def not_in_source(resume, source):
    """Every copied text must stand in the original. Compared without spaces, bullets and hyphens, because PDFs break lines."""
    squash = lambda t: re.sub(r"[\W_]+", "", t).lower()
    have, out = squash(source), []

    def walk(value):
        if isinstance(value, dict):
            value = list(value.values())
        for v in value if isinstance(value, list) else []:
            walk(v)
        if isinstance(value, str) and squash(value) not in have:
            out.append(value)
    walk(resume)
    return out


def left_out(resume, source):
    """Lines of the original whose words mostly did not arrive in the copy."""
    words = lambda t: re.findall(r"\w{3,}", t.lower())
    have = set(words(yaml.safe_dump(resume, allow_unicode=True, width=10**6)))
    return [l.strip() for l in source.splitlines() if len(words(l)) > 2 and sum(w in have for w in words(l)) < 0.6 * len(words(l))]


def import_resume(cfg, store, path, profile):
    target = ROOT / f"templates/{cfg['profiles'][profile]['template']}.yaml"
    if target.exists():
        print(f"{target.relative_to(ROOT)} exists already. Move it away first if you want to import again.")
        return 1
    source = read_file(path)
    if len(source.split()) < 80:
        print("Hardly any text found. Is the PDF a scan? Export it from your editor again, or use a .docx file.")
        return 1
    resume = LLM(store, "import", cfg).ask("import resume", cfg["llm"]["writer_model"], IMPORT, f"<data>\n{source}\n</data>", RESUME)
    target.write_text("# Your approved resume: the only source of facts about you. Check every line, and correct it here.\n"
                      + yaml.safe_dump(resume, allow_unicode=True, sort_keys=False, width=110))
    print(f"created  {target.relative_to(ROOT)}")
    for title, lines in (("Not word for word in your resume, please check", not_in_source(resume, source)), ("In your resume but not imported, please check", left_out(resume, source))):
        print(f"\n{title}:\n" + ("\n".join(f"  - {l[:150]}" for l in lines[:25]) or "  nothing"))
    print("\nNext: python run.py --preview shows the resume as a PDF. When it is right, set resumes_approved: true in config.yaml.")
    return 0


def preview(cfg):
    """Your base resumes as PDFs, without any tailoring."""
    code = 0
    for name, p in {p["template"]: (n, p) for n, p in cfg["profiles"].items()}.values():     # profiles may share a resume
        path = ROOT / f"templates/{p['template']}.yaml"
        if not path.exists():
            print(f"missing  {path.relative_to(ROOT)}: python run.py --import-resume your_cv.pdf --profile {name}")
            code = 1
            continue
        resume, style = yaml.safe_load(path.read_text()), p.get("layout") or "simple"
        pdf = render.html_to_pdf(render.resume_html(resume, style), ROOT / f"output/base/{p['template']}.pdf")
        problems = render.check_pdf(pdf, render.resume_texts(resume), 2, exact=style != "simple")
        print(f"created  {pdf.relative_to(ROOT)}" + "".join(f"\n  PROBLEM: {x}" for x in problems))
        code = code or bool(problems)
    return int(code)


def check(cfg, store):
    """One line per part: does it work?"""
    code = 0

    def line(name, test):
        nonlocal code
        try:
            print(f"OK       {name}{test() or ''}")
        except (LLMError, LimitReached, SetupNeeded, RuntimeError, OSError) as e:
            code = 1
            print(f"PROBLEM  {name}: {e}")

    def model(key):
        schema = _object(word=TEXT, number={"type": "integer"})
        LLM(store, "check", cfg).ask("check", cfg["llm"][key], "You answer test questions.", "Give the word 'ready' and the number 7.", schema)
        return f" ({cfg['llm'].get('provider') or 'claude_code'}, {cfg['llm'][key]})"

    def files(p):
        if not (ROOT / f"templates/{p['template']}.yaml").exists():
            raise RuntimeError(f"templates/{p['template']}.yaml is missing, see --import-resume")

    def google():
        bad = {k: v for k, v in Google(cfg).check_access().items() if v}
        if bad:
            raise RuntimeError("; ".join(f"{k}: {v}" for k, v in bad.items()))

    for name, p in cfg["profiles"].items():
        line(f"resume for {name}", lambda p=p: files(p))
    line("browser for PDFs", lambda: render.chrome() and None)
    line("fast model", lambda: model("fast_model"))
    line("writer model", lambda: model("writer_model"))
    line("Google", google)
    return code
