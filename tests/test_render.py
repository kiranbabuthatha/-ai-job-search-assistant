import pytest

from jobagent.render import clean_title
from jobagent.sources.boards import real_name


@pytest.mark.parametrize("raw,clean", [
    ("Technical SEO Manager - fully remote within Europe (m/f/d)", "Technical SEO Manager"),
    ("Senior Product Analyst - Shop Analytics (all genders)", "Senior Product Analyst - Shop Analytics"),
    ("Senior Data Analyst, Product", "Senior Data Analyst, Product"),
])
def test_clean_title(raw, clean):
    assert clean_title(raw) == clean


def test_company_spelling_comes_from_the_post():
    assert real_name("sampletravel", "SampleTravel is great. Visit sampletravel.com. At SampleTravel we") == "SampleTravel"
    assert real_name("back-market", "Join Back Market today") == "Back Market"
    assert real_name("acme-corp", "nothing here") == "Acme Corp"
