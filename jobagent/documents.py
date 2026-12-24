"""One job -> tailored CV and cover letter, checked, as DOCX, PDF and notes. Used by the pipeline."""
import re
from datetime import date

import yaml

from . import facts, render, research, reviewer, writer
from .config import ROOT
from .docx_out import docx_text, letter_docx, resume_docx


def slug(text, limit=40):
    return re.sub(r"[^A-Za-z0-9]+", "-", render.clean_title(text)).strip("-")[:limit].strip("-")


def base_resume(cfg, profile):
    return yaml.safe_load((ROOT / f"templates/{cfg['profiles'][profile]['template']}.yaml").read_text())


def _problems(cfg, llm, base, resume, letter, job, pages):
    """Code checks first; the reviewer agent only runs when they pass, to save tokens."""
    company = "\n".join(p["text"] for p in pages)
    r = facts.check_resume(base, resume)
    l = facts.check_letter(base, "\n".join(letter["paragraphs"]), f"{job.company} {job.title}\n{job.description}", company)
    r += [f"style, resume summary: {s}" for s in facts.style_problems(resume["summary"])]
    l += [f"style, letter: {s}" for s in facts.style_problems("\n".join(letter["paragraphs"]))]
    if not r and not l:
        for i in reviewer.review(llm, cfg["llm"]["writer_model"], base, resume, letter["paragraphs"], job, pages):
            (r if i["where"] == "resume" else l).append(f"\"{i['quote']}\": {i['why']}")
    return r, l


def make(cfg, llm, store, job, result, row):
    """Returns {status, folder, name, files, problems}. Files are written to output/."""
    model, style, me = cfg["llm"]["writer_model"], cfg["profiles"][job.profile].get("layout") or "simple", cfg["candidate"]
    photo = style != "simple"
    base = base_resume(cfg, job.profile)
    pages = research.company(llm, cfg["llm"]["fast_model"], store, job)
    folder = ROOT / "output" / f"{date.today().isoformat()}_{slug(job.company)}_{slug(job.title)}"
    folder.mkdir(parents=True, exist_ok=True)
    stem = f"{slug(job.company)}_{slug(job.title)}"
    cv_pdf, letter_pdf = folder / f"{stem}_CV.pdf", folder / f"{stem}_CoverLetter.pdf"
    today = f"{date.today().day} {date.today():%B %Y}"

    def layout(resume, letter):
        render.html_to_pdf(render.resume_html(resume, style), cv_pdf)
        render.html_to_pdf(render.letter_html(resume, job, letter["paragraphs"], today), letter_pdf)
        return (render.check_pdf(cv_pdf, render.resume_texts(resume), 2, exact=photo),
                render.check_pdf(letter_pdf, letter["paragraphs"] + [render.signature(resume)], 1))

    resume = writer.tailor(llm, model, base, job, row, me)
    letter = writer.letter(llm, model, base, job, row, pages, me)
    bad_cv, bad_letter = _problems(cfg, llm, base, resume, letter, job, pages)
    fit_cv, fit_letter = layout(resume, letter)
    first = bad_cv + fit_cv + bad_letter + fit_letter
    if first:                                             # one rewrite, only of the part with problems
        if bad_cv + fit_cv:
            resume = writer.tailor(llm, model, base, job, row, me, bad_cv + fit_cv)
        if bad_letter + fit_letter:
            letter = writer.letter(llm, model, base, job, row, pages, me, bad_letter + fit_letter)
        bad_cv, bad_letter = _problems(cfg, llm, base, resume, letter, job, pages)
        fit_cv, fit_letter = layout(resume, letter)
    left = bad_cv + fit_cv + bad_letter + fit_letter

    cv_docx, letter_doc = folder / f"{stem}_CV.docx", folder / f"{stem}_CoverLetter.docx"
    resume_docx(resume, cv_docx, photo)
    letter_docx(resume, job, letter["paragraphs"], today, letter_doc)
    squash = lambda t: re.sub(r"[\s*]", "", t)
    if any(squash(t) not in squash(docx_text(cv_docx)) for t in render.resume_texts(resume)):
        left.append("the DOCX CV does not contain the same text as the PDF")
    notes = folder / "job_notes.md"
    notes.write_text(_notes(job, result, letter, pages, first, left), encoding="utf-8")
    return {"status": "Needs Review" if left else "Ready to Apply", "folder": folder, "problems": left,
            "files": {"cv": cv_pdf, "letter": letter_pdf, "cv_docx": cv_docx, "letter_docx": letter_doc, "notes": notes}}


def _notes(job, result, letter, pages, first, left):
    lines = lambda items: "\n".join(f"- {i}" for i in items) or "- none"
    return f"""# {job.title}, {job.company}

- Link: {job.url}
- Place: {job.location}
- Posted: {job.posted or 'unknown'}
- Source: {job.source}

## Score: {result['score']}
{result['reason']}

Requirements met:
{lines(result['met'])}

Gaps:
{lines(result['gaps'] + job.flags)}

## Truthfulness check
Problems left for you to check:
{lines(left)}

Problems found in the first draft and sent back for a rewrite:
{lines(first)}

## Company facts used in the cover letter
{lines(f"{f['fact']} (source: {f['source']})" for f in letter['company_facts'])}

Pages read:
{lines(p['url'] for p in pages)}

## Saved job description
{job.description}
"""
