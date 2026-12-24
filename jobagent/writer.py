"""Agent 2, the writer (the strong model): describes the role, tailors the resume and writes the cover letter.

It returns only the changed parts as JSON. Code puts them into a copy of the base resume, so employers,
titles, dates, education and layout cannot change.
"""
import copy

STYLE = """Style: {english} English. Plain, specific sentences a real person would write. No em-dashes or en-dashes. No filler ("passionate",
"proven track record", "leverage", "excited"). No flattery. Do not start several sentences the same way."""

DESCRIBE = "Summarise a job for a spreadsheet, using only the given text. {english} English, plain words, no em-dashes."
DESCRIBE_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["about", "products"], "properties": {
    "about": {"type": "string", "description": "2 short sentences, at most 40 words together: what the company does, then what this role is responsible for"},
    "products": {"type": "string", "description": "The product, platform or business area this role works on, at most 15 words, no full sentence, for example: Checkout and Payments. The company's main product counts if the role works on it. Only if the text names none of these, exactly: Not stated"}}}

RESUME = """You tailor one resume to one job. You may only reorder, select and rephrase what is in the base resume.
Hard rules:
- Never add a skill, tool, number, result, responsibility, year count or language level that is not in the base resume.
- A bullet may only use facts from that same bullet. Never move a fact to another job. Keep every number exactly as written.
- Keep who did what: "partnered with", "co-designed" and "contributed" must not become "led" or "built".
- Do not claim a requirement the candidate lacks. Leave it out.
- Skill items must be copied exactly from the base resume. Keep all items that matter for the job, drop at most a third.
What to change:
- headline: 3 to 5 short terms separated by " | ", at most 95 characters, first the candidate's own level and field.
- summary: 3 to 4 sentences, 380 to 520 characters, aimed at this job, no company name. Include one or two of the strongest measured results that fit the job.
- skills: reorder groups and items so the most relevant come first.
- bullets: rephrase at most 6 in total, only where it brings out a real match. Similar length to the original.
- order: for each job, the new order of its bullets, most relevant first.
Bold with **double asterisks**: at most 2 terms per bullet and 12 in total, only terms the job post also uses.
""" + STYLE
RESUME_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["headline", "summary", "skills", "bullets", "order"], "properties": {
    "headline": {"type": "string"}, "summary": {"type": "string"},
    "skills": {"type": "array", "items": {"type": "object", "additionalProperties": False, "required": ["title", "items"],
               "properties": {"title": {"type": "string", "description": "A group title from the base resume"}, "items": {"type": "array", "items": {"type": "string"}}}}},
    "bullets": {"type": "array", "items": {"type": "object", "additionalProperties": False, "required": ["id", "text"],
                "properties": {"id": {"type": "string", "description": "Bullet id such as 1.3"}, "text": {"type": "string"}}}},
    "order": {"type": "array", "items": {"type": "array", "items": {"type": "string"}}, "description": "One list of bullet ids per job"}}}

LETTER = """You write a one-page cover letter for one job, as the candidate, in the first person.
Hard rules:
- Everything about the candidate must come from the resume given. Never add skills, numbers or experience. If a requirement is not met, do not claim it.
- Say "I" only for what the candidate did. Keep shared work shared.
- "15+" in the resume means 15 or more: write "15+" or "at least 15", never "more than 15" or "over 15".
- State company facts only if they are in the job post or company pages given, and list each with its source.
Content, 230 to 300 words in 4 paragraphs:
1. The role, and one specific thing about the product or the problem this role solves that connects to the candidate's work.
2 and 3. Two or three concrete requirements or product areas from the post, each linked to real evidence from the resume.
4. What the candidate could contribute in the first months, as a realistic suggestion, then a short closing sentence.
Do not mention salary, visa, or weaknesses. {letter_note}
""" + STYLE
LETTER_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["paragraphs", "company_facts"], "properties": {
    "paragraphs": {"type": "array", "items": {"type": "string"}, "description": "Body only, no greeting or sign-off"},
    "company_facts": {"type": "array", "items": {"type": "object", "additionalProperties": False, "required": ["fact", "source"],
                      "properties": {"fact": {"type": "string"}, "source": {"type": "string", "description": "URL, or: job post"}}}}}}


def numbered(resume):
    """The resume as text, with bullet ids the model can refer to."""
    out = [f"Headline: {resume['headline']}", f"Summary: {resume['summary']}", "Skills:"]
    out += [f"- {g['title']}: {' | '.join(g['items'])}" for g in resume["skills"]]
    for i, e in enumerate(resume["experience"], 1):
        out.append(f"Job {i}: {e['title']}, {e['org']}, {e['dates']}")
        out += [f"  {i}.{n} {b.replace('**', '')}" for n, b in enumerate(e["bullets"], 1)]
    out += ["Achievements:"] + [f"- {a['title']}: {a['text'].replace('**', '')}" for a in resume.get("achievements") or []]
    out += ["Education:"] + [f"- {e['title']}, {e['org']}, {e['dates']}" for e in resume["education"]]
    out += ["Languages: " + ", ".join(f"{l['name']} {l['level']}" for l in resume["languages"])]
    return "\n".join(out)


def job_text(job, row):
    """Your sheet row comes first: if you edited it, your version wins."""
    keep = ("Job Role", "Place", "Job Type", "About Company Role", "Products Supported")
    return "Sheet row (the candidate's own version, wins over the post):\n" + "\n".join(f"{k}: {row.get(k, '')}" for k in keep) + f"\n\n<data>\n{job.description[:9000]}\n</data>"


def fix_note(problems):
    return "" if not problems else "\n\nYour last version had these problems. Fix every one, by removing the claim or using the resume's own wording:\n- " + "\n- ".join(problems)


def fill(text, me):
    """The candidate's own settings in a prompt. Plain replacement, because the prompts contain other braces."""
    return text.replace("{english}", me["english"]).replace("{letter_note}", me["letter_note"])


def describe(llm, model, job, me):
    return llm.ask("role summary", model, fill(DESCRIBE, me), f"Company: {job.company}\nTitle: {job.title}\n<data>\n{job.description[:6000]}\n</data>", DESCRIBE_SCHEMA)


def without_repeats(groups):
    """One base item is a comma list ("Data visualization, Web analytics, ..."). Drop a part of it that is also listed on its own."""
    single = {i.lower() for g in groups for i in g["items"]}
    out = []
    for g in groups:
        items = []
        for i in g["items"]:
            parts = i.split(", ")
            keep = [p for p in parts if p.lower() not in single] if len(parts) > 1 else parts
            items += [", ".join(keep)] if keep else []
        out.append({**g, "items": items})
    return out


def apply_changes(base, out):
    """Put the model's changes into a copy of the base resume. Anything malformed falls back to the original."""
    r = copy.deepcopy(base)
    r["headline"], r["summary"] = out["headline"].strip(), out["summary"].strip()
    exact = {i.lower(): i for g in base["skills"] for i in g["items"]}
    groups = {g["title"].lower().rstrip(":"): g for g in base["skills"]}
    skills = []
    for g in out["skills"]:
        old = groups.pop(g["title"].lower().rstrip(":"), None)
        if old and g["items"]:
            skills.append({**old, "items": [exact.get(i.lower(), i) for i in dict.fromkeys(g["items"])]})
    r["skills"] = without_repeats(skills + list(groups.values())) if skills else base["skills"]
    changed = {b["id"]: b["text"].strip().lstrip("•- ") for b in out["bullets"]}
    for i, e in enumerate(r["experience"], 1):
        ids = [f"{i}.{n}" for n in range(1, len(e["bullets"]) + 1)]
        text = {k: changed.get(k, b) for k, b in zip(ids, e["bullets"])}
        wish = out["order"][i - 1] if len(out["order"]) >= i else []
        order = [k for k in dict.fromkeys(wish) if k in text]
        e["bullets"] = [text[k] for k in order + [k for k in ids if k not in order]]
    return r


def tailor(llm, model, base, job, row, me, problems=()):
    out = llm.ask("resume", model, fill(RESUME, me), f"Base resume:\n{numbered(base)}\n\nJob:\n{job_text(job, row)}{fix_note(problems)}", RESUME_SCHEMA)
    return apply_changes(base, out)


def letter(llm, model, resume, job, row, pages, me, problems=()):
    company = "\n\n".join(f'<data source="{p["url"]}">\n{p["text"]}\n</data>' for p in pages) or "No company pages available. Use only the job post."
    return llm.ask("cover letter", model, fill(LETTER, me), f"Resume:\n{numbered(resume)}\n\nJob:\n{job_text(job, row)}\n\nCompany pages:\n{company}{fix_note(problems)}", LETTER_SCHEMA)
