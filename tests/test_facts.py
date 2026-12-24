import copy

import pytest

from jobagent import facts
from jobagent.writer import apply_changes

BASE = {
    "name": "Test Person", "headline": "Senior Product Analyst | SQL", "contact": {"email": "a@b.c"},
    "summary": "Analyst with 6+ years in data roles, expert in SQL.",
    "skills": [{"title": "Tools", "inline": False, "items": ["SQL", "Python", "BigQuery", "GA4"]}, {"title": "Methods", "inline": False, "items": ["A/B Testing"]}],
    "experience": [{"org": "Sample Shop", "place": "Berlin", "title": "Senior Analyst", "dates": "01/2021 - 06/2024", "page": 1,
                    "bullets": ["Owned **15+ A/B tests** end to end.", "Partnered with engineering on SQL pipelines, lifting clicks 9%."]},
                   {"org": "Demo Corp", "place": "Hamburg", "title": "Data Assistant", "dates": "03/2017 - 12/2019", "page": 2,
                    "bullets": ["Reduced delays by 70% through root cause analysis."]}],
    "achievements": [{"title": "Impact", "text": "Protected $8M."}],
    "education": [{"org": "Uni", "place": "DE", "title": "MSc", "dates": "2019"}], "languages": [{"name": "Deutsch", "level": "B1", "dots": 3}],
}


def changed(**kw):
    r = copy.deepcopy(BASE)
    r.update(kw)
    return r


def with_bullet(job, n, text):
    r = copy.deepcopy(BASE)
    r["experience"][job]["bullets"][n] = text
    return r


def test_unchanged_resume_passes():
    assert facts.check_resume(BASE, copy.deepcopy(BASE)) == []


def test_honest_rephrasing_passes():
    assert facts.check_resume(BASE, with_bullet(0, 0, "Ran **15+ A/B tests** from start to finish.")) == []


@pytest.mark.parametrize("resume,word", [
    (with_bullet(0, 0, "Owned 25+ A/B tests end to end."), "25+"),                       # inflated number
    (with_bullet(0, 1, "Built SQL pipelines in Snowflake, lifting clicks 9%."), "snowflake"),  # invented tool
    (with_bullet(0, 1, "Built pipelines with airflow, lifting clicks 9%."), "airflow"),   # invented tool, lower case
    (with_bullet(1, 0, "Reduced delays by 9% through root cause analysis."), "9%"),       # number from another job
    (changed(summary="Analyst with 12+ years in data roles."), "12+"),                    # inflated years
    (changed(summary="Analyst with 6+ years, certified in Tableau."), "tableau"),
    (changed(headline="Senior Product Analyst | Amplitude"), "amplitude"),
])
def test_invented_claims_are_caught(resume, word):
    assert any(word in p for p in facts.check_resume(BASE, resume))


@pytest.mark.parametrize("field,value", [
    ("education", [{"org": "Uni", "place": "DE", "title": "PhD", "dates": "2019"}]), ("languages", [{"name": "Deutsch", "level": "C1", "dots": 4}]),
])
def test_fixed_sections_cannot_change(field, value):
    assert facts.check_resume(BASE, changed(**{field: value}))


def test_changed_title_or_dates_are_caught():
    r = copy.deepcopy(BASE)
    r["experience"][0]["title"] = "Head of Analytics"
    assert facts.check_resume(BASE, r)


def test_new_skill_item_is_caught():
    r = copy.deepcopy(BASE)
    r["skills"][0]["items"].append("Snowflake")
    assert any("Snowflake" in p for p in facts.check_resume(BASE, r))


def test_letter_numbers_and_tools():
    job, company = "We use Looker for our Smart Basket product.", "Acme serves 3 million customers."
    assert facts.check_letter(BASE, "At Sample Shop I owned 15+ A/B tests. Your Smart Basket product serves 3 million customers.", job, company) == []
    assert facts.check_letter(BASE, "I improved conversion by 35%.", job, company)
    assert facts.check_letter(BASE, "I have used Amplitude daily.", job, company)


def test_apply_changes_keeps_every_bullet_and_ignores_bad_ids():
    out = {"headline": "H", "summary": "S", "skills": [{"title": "Methods", "items": ["a/b testing"]}],
           "bullets": [{"id": "1.2", "text": "New text"}, {"id": "9.9", "text": "x"}], "order": [["1.2", "7.7"], []]}
    r = apply_changes(BASE, out)
    assert r["experience"][0]["bullets"] == ["New text", BASE["experience"][0]["bullets"][0]]
    assert r["experience"][1] == BASE["experience"][1]
    assert [g["title"] for g in r["skills"]] == ["Methods", "Tools"] and r["skills"][0]["items"] == ["A/B Testing"]


def test_style_rules():
    assert facts.style_problems("I am passionate about data — really")
    assert facts.style_problems("I worked there 2019–2020 and ran tests.") == []


def test_number_formats_and_word_forms_are_not_false_alarms():
    base = "Owned 15+ A/B tests with experimental design on ~50K pairs."
    assert facts.untraced("I owned 15 tests on 50,000 pairs. SEO Experiments", base, "SEO") == []
    assert facts.untraced("I owned 20+ tests.", base) == ["20+"]
    assert facts.untraced("Owned 15+ tests", "Owned 15 tests") == ["15+"]


def test_comma_list_skill_items_may_be_split():
    base = copy.deepcopy(BASE)
    base["skills"][0]["items"].append("Web analytics, Looker Studio")
    r = copy.deepcopy(base)
    r["skills"][0]["items"] = ["SQL", "Looker Studio"]
    assert facts.check_resume(base, r) == []


def test_more_than_overstates_a_plus_number():
    base = "Owned 15+ tests, reused by 5+ analysts, on 50,000+ URLs. Grew 20% over 12 months."
    for claim in ("I owned more than 15 tests", "reused by more than five analysts", "across over 50,000 URLs"):
        assert len(facts.overstated(claim, base)) == 1, claim
    for fine in ("at least 15 tests", "15+ tests", "grew 20% over 12 months", "more than 20%"):
        assert facts.overstated(fine, base) == [], fine


def test_a_skill_is_not_listed_twice():
    from jobagent.writer import without_repeats
    groups = [{"title": "A", "items": ["Customer segmentation", "Web analytics, Looker Studio, Customer segmentation", "High Autonomy, End to End Ownership"]}]
    assert without_repeats(groups)[0]["items"] == ["Customer segmentation", "Web analytics, Looker Studio", "High Autonomy, End to End Ownership"]
