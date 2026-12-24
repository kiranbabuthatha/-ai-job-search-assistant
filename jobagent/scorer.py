"""Agent 1, the scorer (the fast model): how well does each job match? Several jobs per call to save tokens."""
import re

import yaml

from .config import ROOT

def system(cfg, profile):
    me = cfg["candidate"]
    return f"""You score job posts for one candidate. Be strict and realistic: a recruiter reads the result.

Points: must-have requirements met by evidence in the profile (50), level and type of experience (20),
place and language fit (15), focus of the role (15).
Focus: {cfg["profiles"][profile].get("focus") or "the main duties of the job match the profile."}
The candidate works in: {", ".join(me["languages"])}. If fluency in another language is clearly required, score at most 40 and set language to "missing".
A post written in another language with no stated level: set language to "unclear" and do not cap the score. In all other cases it is "fine".
Asking for more years than the candidate has is a gap, not a cap.
Use only the profile as evidence. Name gaps honestly. {me["english"]} English, short plain phrases, no em-dashes."""

SCHEMA = {"type": "object", "additionalProperties": False, "required": ["jobs"], "properties": {"jobs": {"type": "array", "items": {
    "type": "object", "additionalProperties": False,
    "required": ["id", "score", "language", "met", "gaps", "reason"],
    "properties": {
        "id": {"type": "string"}, "score": {"type": "integer"},
        "language": {"type": "string", "enum": ["fine", "unclear", "missing"]},
        "met": {"type": "array", "items": {"type": "string"}, "description": "Up to 5 must-haves met"},
        "gaps": {"type": "array", "items": {"type": "string"}, "description": "Requirements not met, up to 5, at most 12 words each, most important first, empty if none"},
        "reason": {"type": "string", "description": "One or two sentences"}}}}}}

SKIP = re.compile(r"benefit|we offer|what we offer|perks|wir bieten|bieten wir|equal opportunit|diversity|privacy|datenschutz|how to apply|(recruit|hiring|interview)\w* process|your contact|additional information|zusätzliche informationen", re.I)
NEEDS = re.compile(r"require|qualif|profil|you bring|you have|you.ll need|we.re looking for|about you|who you are|skills|das bringst|was du mitbringst|must", re.I)
DUTIES = re.compile(r"your role|responsib|what you.ll|you will|aufgaben|tasks|the role|mission|job description|stellenbeschreibung|deine rolle", re.I)


def extract(text):
    """The parts of a post that matter for scoring: a short intro, requirements first, then duties."""
    parts = {"intro": [], "duties": [], "needs": [], "skip": []}
    now = "intro"
    for line in text.split("\n"):
        if len(line) < 80 and not line.startswith("-"):      # looks like a heading
            now = "skip" if SKIP.search(line) else "needs" if NEEDS.search(line) else "duties" if DUTIES.search(line) else now
        parts[now].append(line)
    intro, duties, needs = ("\n".join(parts[k]) for k in ("intro", "duties", "needs"))
    if len(needs) < 200:                                     # no clear headings: send more of the raw text
        return text[:4500]
    return f"{intro[:700]}\n...\n{duties[:1300]}\n...\n{needs[:4500]}"


def profile_text(cfg, profile):
    r = yaml.safe_load((ROOT / f"templates/{cfg['profiles'][profile]['template']}.yaml").read_text())
    jobs = "\n".join(f"- {e['title'].rstrip('.')}, {e['org']}, {e['dates']}" for e in r["experience"])
    bullets = "\n".join("- " + b.replace("**", "") for e in r["experience"] for b in e["bullets"])
    skills = "; ".join(i for g in r["skills"] for i in g["items"])
    degrees = "; ".join(e["title"] for e in r["education"])
    spoken = ", ".join(f"{l['name']} {l['level']}" for l in r["languages"])
    return f"{r['summary']}\nSkills: {skills}\nRoles:\n{jobs}\nMain work:\n{bullets}\nLanguages: {spoken}. Degrees: {degrees}. {cfg['candidate']['facts']}"


def score(llm, cfg, jobs):
    """Return {job_id: result}. All jobs must share one profile."""
    profile = jobs[0].profile
    posts = "\n\n".join(f'<data id="{j.job_id}">\nTitle: {j.title}\nCompany: {j.company}\nPlace: {j.location}{" (remote)" if j.remote else ""}\n{extract(j.description)}\n</data>' for j in jobs)
    prompt = f"Profile {profile}:\n{profile_text(cfg, profile)}\n\nScore these {len(jobs)} jobs:\n\n{posts}"
    out = llm.ask("scoring", cfg["llm"]["fast_model"], system(cfg, profile), prompt, SCHEMA)
    known = {j.job_id for j in jobs}
    return {r["id"]: {**r, "score": max(0, min(100, r["score"]))} for r in out["jobs"] if r["id"] in known}
