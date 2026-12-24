"""First steps of a new user: import a resume, print it with the simple layout, sign a letter."""
import copy

import pytest
import yaml

from jobagent import docx_out, facts, render, setup
from jobagent.config import ROOT
from jobagent.models import Job

EXAMPLE = yaml.safe_load((ROOT / "examples/resume.example.yaml").read_text())


def text_of(r):
    parts = [r["name"], r["headline"], *[str(v) for v in r["contact"].values()], r["summary"]]
    parts += [g["title"] + ": " + ", ".join(g["items"]) for g in r["skills"]]
    parts += [x for e in r["experience"] + r["education"] for x in (e["org"], e["place"], e["title"], e["dates"], *e.get("bullets", []))]
    return "\n".join(parts + [a["title"] + "\n" + a["text"] for a in r["achievements"]] + [f"{l['name']} {l['level']}" for l in r["languages"]])


def test_import_is_checked_against_the_original():
    source = text_of(EXAMPLE).replace("**", "").replace("recommendation", "recommen-\ndation")
    assert setup.not_in_source(EXAMPLE, source) == [] and setup.left_out(EXAMPLE, source) == []
    wrong = copy.deepcopy(EXAMPLE)
    wrong["experience"][0]["bullets"][0] = "Ran 20 A/B tests end to end."
    assert setup.not_in_source(wrong, source) == ["Ran 20 A/B tests end to end."]
    del wrong["experience"][1]
    assert any("churn report" in l for l in setup.left_out(wrong, source))


def test_an_import_never_overwrites(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(setup, "ROOT", tmp_path)
    (tmp_path / "templates").mkdir()
    (tmp_path / "templates/me.yaml").write_text("mine")
    cfg = {"profiles": {"P": {"template": "me"}}, "llm": {}}
    assert setup.import_resume(cfg, None, tmp_path / "cv.pdf", "P") == 1
    assert (tmp_path / "templates/me.yaml").read_text() == "mine" and "exists already" in capsys.readouterr().out


def test_the_example_passes_the_fact_check():
    assert facts.check_resume(EXAMPLE, copy.deepcopy(EXAMPLE)) == []


def test_missing_parts_leave_no_gaps():
    r = copy.deepcopy(EXAMPLE)
    del r["achievements"]
    r["contact"] = {"email": "a@b.c", "phone": ""}
    html = render.resume_html(r)
    assert "Key Achievements" not in html and "•  &nbsp;•" not in html and "None" not in html
    assert render.signature(EXAMPLE) == "Alex Example" and render.signature({"name": "X", "signature": "Y Z"}) == "Y Z"


def test_simple_pdf_and_word_file(tmp_path):
    try:
        render.chrome()
    except RuntimeError:
        pytest.skip("no Chrome here")
    pdf = render.html_to_pdf(render.resume_html(EXAMPLE), tmp_path / "cv.pdf")
    assert render.check_pdf(pdf, render.resume_texts(EXAMPLE), 2, exact=False) == []
    long = copy.deepcopy(EXAMPLE)
    long["experience"] *= 16
    assert "pages instead of 2" in render.check_pdf(render.html_to_pdf(render.resume_html(long), tmp_path / "long.pdf"), [], 2, exact=False)[0]
    job = Job("t", "Acme", "Analyst (m/f/d)", "https://x.test", "Berlin", "")
    letter = render.html_to_pdf(render.letter_html(EXAMPLE, job, ["Hello there."], "1 January 2026"), tmp_path / "l.pdf")
    assert render.check_pdf(letter, ["Hello there.", "Alex Example"], 1) == []
    docx_out.resume_docx(EXAMPLE, tmp_path / "cv.docx")
    words = setup.read_file(tmp_path / "cv.docx")
    assert "Sample Shop GmbH" in words and "alex@example.com" in words
