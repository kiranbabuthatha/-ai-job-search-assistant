"""A normal web search, done by the model if its provider offers one, limited to employers' own job pages.

It only returns links. Code then reads the job from the employer's feed, so closed jobs and
anything the model might misremember never get through. New company boards are remembered.
"""
from .boards import board_from_url

SITES = ["job-boards.greenhouse.io", "job-boards.eu.greenhouse.io", "boards.greenhouse.io", "jobs.lever.co", "jobs.eu.lever.co",
         "jobs.ashbyhq.com", "jobs.personio.de", "jobs.personio.com", "jobs.smartrecruiters.com"]
SYSTEM = ("You find job postings with web search. Run each query you are given exactly once, passing the given sites as allowed_domains. "
          "Return every result link that looks like a job posting or a company job board. Do not judge or filter them.")
SCHEMA = {"type": "object", "properties": {"urls": {"type": "array", "items": {"type": "string"}}}, "required": ["urls"], "additionalProperties": False}


def discover(llm, model, queries):
    prompt = "Sites (use as allowed_domains):\n" + "\n".join(SITES) + "\n\nQueries:\n" + "\n".join(queries)
    urls = llm.ask("web search", model, SYSTEM, prompt, SCHEMA, web_search=True, timeout=420)["urls"]
    return sorted({b for b in map(board_from_url, urls) if b})
