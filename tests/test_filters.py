from datetime import date

import pytest

from jobagent import filters as f
from jobagent.config import CANDIDATE, ROOT, Config
from jobagent.models import Job

CFG = Config(ROOT / "config.example.yaml")
CFG["filters"]["min_salary_eur"] = 70000
ME = CANDIDATE | {"home_city": "Berlin", "permit_note": "New permit needed for {country}", "needs_sponsorship_in": ["United Kingdom", "Ireland"]}
TODAY = date(2026, 12, 23)


def job(title="Senior Product Analyst", loc="Berlin, Germany", text="You work with SQL.", **kw):
    return Job("test", kw.pop("company", "Acme GmbH"), title, "https://x.test/1", loc, text, **kw)


@pytest.mark.parametrize("title,profile", [
    ("Senior Product Analyst (m/f/d)", "PRODUCT_ANALYST"), ("Product Data Analyst", "PRODUCT_ANALYST"),
    ("Data Analyst - Product", "PRODUCT_ANALYST"), ("Technical SEO Manager", "SEO_GEO_AEO"),
    ("SEO & GEO Lead (w/m/d)", "SEO_GEO_AEO"), ("Head of SEO and AEO", "SEO_GEO_AEO"),
    ("Organic Discovery, Growth Engineer", "SEO_GEO_AEO"),
    ("Werkstudent SEO", None), ("(Junior) SEO Manager", None), ("Senior Product Manager", None),
    ("Geopolitics Analyst", None), ("SEO Internship", None), ("Data Engineer", None),
])
def test_title_profile(title, profile):
    assert CFG.profile_for(title) == profile


@pytest.mark.parametrize("text,want", [
    ("Fluent German and English skills", "yes"), ("German (C1) required", "yes"), ("Native or fluent in German", "yes"),
    ("Very good command of written and spoken German", "yes"), ("Sehr gute Deutschkenntnisse in Wort und Schrift", "yes"),
    ("Du sprichst fließend Deutsch und Englisch", "yes"), ("Deutsch auf C1-Niveau", "yes"), ("German language skills at B2 level", "yes"),
    ("Fluent English; German is a plus", "no"), ("Fluent in English, German is nice to have", "no"),
    ("Strong knowledge of the German market", "no"), ("You speak English fluently", "no"),
    ("German skills at B1 level", "unclear"), ("Good German language knowledge", "unclear"),
])
def test_german(text, want):
    assert f.german_required(text) == want


@pytest.mark.parametrize("loc,remote,text,tier", [
    ("Berlin, Germany", False, "", 1), ("Munich", False, "", 2), ("Germany", True, "", 1),
    ("Amsterdam, Netherlands", False, "", 4), ("Remote", True, "Work remote within Europe.", 3),
    ("London, UK", False, "We offer visa sponsorship.", 5),
])
def test_place_kept(loc, remote, text, tier):
    j = job(loc=loc, text=text, remote=remote)
    assert f.place(j, ME) is None and j.tier == tier


@pytest.mark.parametrize("loc,text", [
    ("London, UK", ""), ("London", "We do not offer visa sponsorship"), ("New York, USA", ""), ("Manila, Philippines", ""), ("Dublin, Ireland", ""),
])
def test_place_dropped(loc, text):
    assert f.place(job(loc=loc, text=text), ME)


@pytest.mark.parametrize("pay,top", [
    ("EUR 70000 - EUR 85000 - yearly", 85000), ("€38,000–48,000", 48000), ("45.000 € - 60.000 €", 60000), ("€65k - €80k", 80000),
    ("$81K - $87K", None), ("4.500 € pro Monat", None), ("", None),
])
def test_salary(pay, top):
    assert f.salary_max_eur(pay) == top


def test_salary_filter_only_drops_when_maximum_is_too_low():
    assert "salary" in f.check(job(salary="€45,000 - €60,000"), CFG, TODAY)
    assert f.check(job(salary="€60,000 - €80,000"), CFG, TODAY) is None
    assert f.check(job(), CFG, TODAY) is None


def test_budget_is_not_a_salary():
    assert f.find_salary(job(text="We raised €50,000,000 in funding.\nLearning budget: €1,500")) == ""


def test_old_post_dropped():
    assert "days ago" in f.check(job(posted="2026-01-01"), CFG, TODAY)


def test_dedupe_across_sources_and_cities():
    a = job(company="Solarhaus", title="Technical SEO Lead (w/m/d)", loc="Berlin")
    b = job(company="Solarhaus B.V.", title="Technical SEO Lead", loc="Munich")
    c = job(company="Solarhaus", title="Head of SEO", loc="Berlin")
    for j in (a, b, c):
        f.place(j, ME)
    assert f.dedupe([b, a, c]) == [a, c]


def test_already_applied():
    applied = [("Sample Bank", "SEO/GEO Manager")]
    assert f.already_applied(job(company="Sample Bank GmbH", title="SEO/GEO Manager (m/f/d)"), applied)
    assert not f.already_applied(job(company="Sample Bank", title="Product Analyst"), applied)


def test_another_home_country(monkeypatch):
    monkeypatch.setattr(f, "PLACE_RX", dict(f.PLACE_RX))
    f.add_places({"Canada": "canada|toronto"})
    me = CANDIDATE | {"home_country": "Canada", "home_city": "Toronto", "permit_note": "Permit for {country}?"}
    near, far = job(loc="Toronto, Canada"), job(loc="Berlin, Germany")
    assert f.place(near, me) is None and near.tier == 1
    assert f.place(far, me) is None and far.tier == 4 and far.flags == ["Permit for Germany?"]


def test_languages_you_speak_are_no_reason_to_drop():
    german, french = job(text="Fluent German required."), job(text="Fluent French required.")
    assert "German" in f.check(german, CFG, TODAY)
    f.check(french, CFG, TODAY)
    assert "May need French" in french.flags
    cfg = CFG | {"candidate": CFG["candidate"] | {"languages": ["English", "German", "French"]}}
    cfg = type("C", (dict,), {"profile_for": lambda self, t: CFG.profile_for(t)})(cfg)
    german, french = job(text="Fluent German required."), job(text="Fluent French required.")
    assert f.check(german, cfg, TODAY) is None and f.check(french, cfg, TODAY) is None and french.flags == []
