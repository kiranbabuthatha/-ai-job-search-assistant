"""Truthfulness check, part 1: plain code, no AI.

The fact bank is the approved base resume of the job's profile. Every number and every tool-like word in
a generated text must appear there. Part 2 (reviewer.py) checks meaning, which code cannot.
"""
import re

NUMBER = re.compile(r"[~$€£]?\d[\d.,]*\s?(?:%|\+|k\b|m\b|bn\b)?\+?", re.I)
WORD = re.compile(r"[A-Za-zÀ-ÿ][\w+#.'’/-]*[\w+#]|[A-Za-z]")
# Skills that are usually written in lower case or look like normal words.
SKILL_WORDS = set("""python sql r java scala javascript typescript react node php ruby go rust spark hadoop kafka airflow dagster fivetran airbyte dbt
snowflake redshift bigquery databricks athena clickhouse postgres mysql mongodb excel tableau looker superset qlik metabase mixpanel amplitude heap segment
snowplow braze optimizely statsig growthbook eppo hotjar fullstory contentsquare posthog kubernetes docker terraform aws gcp azure git github jira
confluence figma wordpress drupal shopify contentful hubspot salesforce marketo ahrefs semrush sistrix screaming botify oncrawl lumar deepcrawl conductor
brightedge majestic moz hreflang schema json-ld cloudflare selenium playwright puppeteer scrapy pandas numpy scikit-learn sklearn tensorflow pytorch
langchain llamaindex pinecone n8n zapier make airops bayesian cuped uplift regression forecasting clustering prophet mba phd certified certification
scrum kanban okr okrs agile""".split())


def plain(text):
    return (text or "").replace("**", "").replace("’", "'")


def numbers(text):
    """'20 %' and '20%' are equal; '$3M' and '12+' keep their meaning."""
    found = set()
    for m in NUMBER.findall(plain(text)):
        n = re.sub(r"\s", "", m.lower()).rstrip(".,").replace(",", "").lstrip("~")
        found.add(re.sub(r"^(\d+)k", r"\g<1>000", n))      # 50K = 50,000
    return found


def words(text):
    return {w.lower().strip(".-'/") for w in WORD.findall(plain(text))} | {p for w in WORD.findall(plain(text)) for p in re.split(r"[/.-]", w.lower()) if p}


def tool_like(text):
    """Words that could name a tool, method or employer: known skills, ACRONYMS, CamelCase, and capitals inside a sentence."""
    out = set()
    for sentence in re.split(r"(?<=[.!?:])\s+|\n", plain(text)):
        for i, w in enumerate(WORD.findall(sentence)):
            w = w.strip(".-'/")
            low = re.sub(r"'s$", "", w.lower())
            if low in SKILL_WORDS or (len(w) > 1 and (re.search(r"[a-z][A-Z]|[A-Z]{2}|\d", w) or (i > 0 and w[0].isupper()))):
                out.add(low)
    return out


def bank_text(resume):
    parts = [resume["headline"], resume["summary"]] + [str(v) for v in resume["contact"].values() if v]
    for g in resume["skills"]:
        parts += [g["title"]] + g["items"]
    for e in resume["experience"] + resume["education"]:
        parts += [e["org"], e["place"], e["title"], e["dates"]] + e.get("bullets", [])
    for a in resume.get("achievements") or []:
        parts += [a["title"], a["text"]]
    for l in resume["languages"]:
        parts += [l["name"], l["level"]]
    return "\n".join(parts)


def untraced(text, source, allowed=""):
    """Numbers and tool-like words in text that appear neither in source nor in allowed."""
    have = source + "\n" + allowed
    ours = numbers(have)
    ours |= {n.rstrip("+") for n in ours}                  # "15" for "15+" claims less, so it is fine. The reverse is not.
    known = words(have)
    stems = {k[:7] for k in known if len(k) >= 7}
    same_stem = lambda w: len(w) >= 7 and w.isalpha() and w not in SKILL_WORDS and w[:7] in stems      # experiments, experimental
    bad_numbers = numbers(text) - ours
    bad_words = {w for w in tool_like(text) if w not in known and not same_stem(w) and not all(p in known for p in re.split(r"[/.-]", w) if p)}
    return sorted(bad_numbers) + sorted(bad_words)


COUNT_WORDS = {w: str(n) for n, w in enumerate("two three four five six seven eight nine ten eleven twelve".split(), 2)}
MORE_THAN = re.compile(r"\b(?:more than|over|above)\s+([~$€£]?\d[\d.,]*k?|" + "|".join(COUNT_WORDS) + r")\b(?!%)", re.I)


def overstated(text, source):
    """'15+' means 15 or more, so 'more than 15' claims too much. 'over 12 months' is fine, because the resume has no '12+'."""
    ours, out = numbers(source), []
    for m in MORE_THAN.finditer(plain(text)):
        n = COUNT_WORDS.get(m[1].lower()) or next(iter(numbers(m[1])), "")
        if n + "+" in ours:
            out.append(f"'{m[0]}' overstates '{n}+', write '{n}+' or 'at least {n}'")
    return out


STYLE = [(r"[—–](?!\d)", "em-dash or en-dash"), (r"passionate", "'passionate'"), (r"\bthrilled|excited to\b", "filler"), (r"\bleverag", "'leverage'"),
         (r"proven track record", "'proven track record'"), (r"dynamic|synerg|cutting-edge|fast-paced|spearhead", "filler word"), (r"I am writing to", "'I am writing to'")]


def style_problems(text):
    return [name for rx, name in STYLE if re.search(rx, text, re.I)]


def check_resume(base, new):
    """Problems in a tailored resume. Empty list = every number, tool and skill is traceable."""
    problems, bank = [], bank_text(base)
    for field in ("name", "contact", "education", "languages", "achievements"):
        if base.get(field) != new.get(field):
            problems.append(f"{field} was changed")
    fixed = lambda r: [(e["org"], e["place"], e["title"], e["dates"], len(e["bullets"])) for e in r["experience"]]
    if fixed(base) != fixed(new):
        problems.append("employers, titles, dates or number of bullets changed")
    have = {i.lower() for g in base["skills"] for i in g["items"]}
    have |= {part.strip() for i in have for part in i.split(",")}       # one base item is itself a comma list
    for g in new["skills"]:
        problems += [f"skill not in base resume: {i}" for i in g["items"] if i.lower() not in have and not all(p in have for p in i.lower().split(", "))]
    for where, text in [("headline", new["headline"]), ("summary", new["summary"])] + [("skills", g["title"]) for g in new["skills"]]:
        problems += [f"{where}: '{x}' is not in the base resume" for x in untraced(text, bank)]
        problems += [f"{where}: {x}" for x in overstated(text, bank)]
    for old_job, new_job in zip(base["experience"], new["experience"]):
        source = "\n".join(old_job["bullets"]) + f"\n{old_job['org']} {old_job['title']} {old_job['place']}"
        for b in new_job["bullets"]:
            problems += [f"bullet at {old_job['org']}: '{x}' does not belong to that job" for x in untraced(b, source)]
            problems += [f"bullet at {old_job['org']}: {x}" for x in overstated(b, source)]
    return problems


def check_letter(base, letter, job_text, company_text):
    """Letter: numbers must come from the resume or the company sources; tools must be in the resume or the job post."""
    bank = bank_text(base)
    return [f"letter: '{x}' cannot be traced" for x in untraced(letter, bank, job_text + "\n" + company_text)] + [f"letter: {x}" for x in overstated(letter, bank)]
