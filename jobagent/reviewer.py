"""Agent 3, the reviewer (the strong model): a separate, sceptical check of meaning. It never sees the writer's prompt or reasons."""
from .writer import numbered

SYSTEM = """You are a strict fact checker. Compare a tailored resume and cover letter with the candidate's base resume.
Report every statement about the candidate that the base resume does not support: added skills, tools, results, scope, seniority or years;
a number attached to a different achievement; shared work presented as solo work; a fact moved to another employer; a claimed requirement with no evidence.
Also report company facts in the letter that appear in neither the job post nor the company pages.
Do not report: reordering, faithful rephrasing, plans clearly worded as suggestions, or style. If everything is supported, return an empty list."""
SCHEMA = {"type": "object", "additionalProperties": False, "required": ["issues"], "properties": {"issues": {"type": "array", "items": {
    "type": "object", "additionalProperties": False, "required": ["where", "quote", "why"], "properties": {
        "where": {"type": "string", "enum": ["resume", "letter"]}, "quote": {"type": "string"}, "why": {"type": "string"}}}}}}


def review(llm, model, base, resume, paragraphs, job, pages):
    company = "\n\n".join(f'<data source="{p["url"]}">\n{p["text"]}\n</data>' for p in pages) or "none"
    prompt = (f"BASE RESUME (the only truth about the candidate):\n{numbered(base)}\n\nTAILORED RESUME:\n{numbered(resume)}\n\n"
              f"COVER LETTER:\n" + "\n\n".join(paragraphs) + f"\n\nJOB POST:\n<data>\n{job.description[:9000]}\n</data>\n\nCOMPANY PAGES:\n{company}")
    return llm.ask("review", model, SYSTEM, prompt, SCHEMA)["issues"]
