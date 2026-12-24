"""Arbeitnow's free job API (no key). Terms: https://www.arbeitnow.com/terms"""
import time
from datetime import datetime, timezone

from ..http import get
from ..models import Job, clean_html


def fetch(wanted, pages=5):
    out = []
    for page in range(1, pages + 1):
        data = get(f"https://www.arbeitnow.com/api/job-board-api?page={page}").json()
        for j in data["data"]:
            if wanted(j["title"]):
                out.append(Job("arbeitnow", j["company_name"].strip(), j["title"].strip(), j["url"], j["location"],
                               clean_html(j["description"]), remote=bool(j["remote"]),
                               posted=datetime.fromtimestamp(j["created_at"], timezone.utc).date().isoformat()))
        if not data["links"].get("next"):
            break
        time.sleep(1)
    return out
