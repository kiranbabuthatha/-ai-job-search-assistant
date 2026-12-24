"""Loads config.yaml and .env, and compiles the title patterns."""
import os
import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
CANDIDATE = {"home_country": "Germany", "home_city": "", "languages": ["English"], "facts": "", "letter_note": "", "english": "British",
             "permit_note": "Check the work permit for {country}", "needs_sponsorship_in": []}


def load_env(path=ROOT / ".env"):
    """KEY=value lines. A value that is already set in the environment wins."""
    for line in path.read_text().splitlines() if path.exists() else []:
        key, sign, value = line.strip().partition("=")
        if sign and value.strip() and not key.startswith("#"):
            os.environ.setdefault(key.strip(), value.strip().strip("\"'"))


class Config(dict):
    def __init__(self, path=ROOT / "config.yaml"):
        if not path.exists():
            raise SystemExit("There is no config.yaml yet. Start with: python run.py --init")
        super().__init__(yaml.safe_load(path.read_text()))
        load_env()
        self["candidate"] = CANDIDATE | {k: v for k, v in (self.get("candidate") or {}).items() if v is not None}
        self.titles = {p: re.compile("|".join(v["titles"]), re.I) for p, v in self["profiles"].items()}
        self.exclude = re.compile(self["exclude_titles"], re.I)

    def profile_for(self, title):
        """Which profile a job title belongs to, or None."""
        if self.exclude.search(title or ""):
            return None
        return next((p for p, rx in self.titles.items() if rx.search(title or "")), None)


def set_value(key, value, path=ROOT / "config.yaml"):
    """Change one 'key: value' line in config.yaml and keep all comments."""
    text = path.read_text()
    new, n = re.subn(rf"(?m)^(\s*{re.escape(key)}:)[^#\n]*?(\s+#.*)?$", lambda m: f"{m[1]} {value}{m[2] or ''}", text)
    if n != 1:
        raise ValueError(f"config.yaml should contain the line '{key}:' exactly once, found {n}")
    path.write_text(new)
