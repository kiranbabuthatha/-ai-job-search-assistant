"""Local memory (SQLite): what was seen, scored and written, so nothing is done or paid for twice."""
import json
import sqlite3
from datetime import datetime

from .config import ROOT

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs(job_id TEXT PRIMARY KEY, data TEXT, first_seen TEXT, state TEXT, reason TEXT, score INT, score_data TEXT);
CREATE TABLE IF NOT EXISTS docs(job_id TEXT PRIMARY KEY, day TEXT, status TEXT, folder TEXT, cv_link TEXT, letter_link TEXT);
CREATE TABLE IF NOT EXISTS cells(job_id TEXT, col TEXT, value TEXT, PRIMARY KEY(job_id, col));
CREATE TABLE IF NOT EXISTS cache(key TEXT PRIMARY KEY, value TEXT, at TEXT);
CREATE TABLE IF NOT EXISTS boards(kind TEXT, name TEXT, found TEXT, fails INT DEFAULT 0, PRIMARY KEY(kind, name));
CREATE TABLE IF NOT EXISTS links(job_id TEXT PRIMARY KEY, url TEXT, added TEXT);
CREATE TABLE IF NOT EXISTS usage(run TEXT, step TEXT, model TEXT, tokens_in INT, tokens_cached INT, tokens_out INT);
"""


class Store:
    def __init__(self, path=ROOT / "data/jobs.db"):
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)

    def q(self, sql, *args):
        with self.db:
            return self.db.execute(sql, args).fetchall()

    def get(self, key):
        r = self.q("SELECT value FROM cache WHERE key=?", key)
        return json.loads(r[0]["value"]) if r else None

    def put(self, key, value):
        self.q("INSERT OR REPLACE INTO cache VALUES(?,?,?)", key, json.dumps(value, ensure_ascii=False), datetime.now().isoformat())
