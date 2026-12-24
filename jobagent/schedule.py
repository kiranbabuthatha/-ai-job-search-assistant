"""When the app runs by itself. macOS: launchd does it. Linux: the lines for cron are printed.

  python run.py --schedule                 show what is on
  python run.py --schedule 2               two runs a day, spread between 08:00 and 18:00
  python run.py --schedule 07:30 12:00     exactly these times
  python run.py --schedule off             everything off
  python run.py --schedule on              on again, with the times in config.yaml
"""
import os
import plistlib
import re
import subprocess
import sys
from pathlib import Path

from .config import ROOT, set_value

LABELS = {"runs": "com.jobsearch.runs", "links": "com.jobsearch.links"}
FIRST, LAST = 8 * 60, 18 * 60       # a number of runs is spread between 08:00 and 18:00
PYTHON = ROOT / ".venv/bin/python"


def spread(n):
    if not 0 <= n <= 24:
        raise ValueError("Choose between 0 and 24 runs a day")
    step = (LAST - FIRST) / max(n - 1, 1)
    return [f"{m // 60:02}:{m % 60:02}" for m in (5 * round((FIRST + i * step) / 5) for i in range(n))]


def parse(words):
    """['3'] or ['08:00', '17:30'] -> sorted times"""
    words = [w for w in re.split(r"[\s,]+", " ".join(words)) if w]
    if len(words) == 1 and words[0].isdigit():
        return spread(int(words[0]))
    for w in words:
        if not re.fullmatch(r"([01]?\d|2[0-3]):[0-5]\d", w):
            raise ValueError(f"'{w}' is not a time like 08:00")
    return sorted({w.zfill(5) for w in words})


def times(cfg):
    return parse([str(t) for t in (cfg.get("schedule") or {}).get("times") or []])


def jobs(cfg):
    """{name: launchd settings} for everything that should be on."""
    base = lambda *args: {"ProgramArguments": [str(PYTHON if PYTHON.exists() else sys.executable), str(ROOT / "run.py"), *args, "--scheduled"], "WorkingDirectory": str(ROOT),
                          "ProcessType": "Background", "StandardOutPath": "/dev/null", "StandardErrorPath": str(ROOT / "data/schedule_errors.log")}
    out, minutes = {}, (cfg.get("schedule") or {}).get("links_every_minutes") or 0
    if times(cfg):
        out["runs"] = {**base(), "StartCalendarInterval": [{"Hour": int(t[:2]), "Minute": int(t[3:])} for t in times(cfg)]}
    if minutes:
        out["links"] = {**base("--links"), "StartInterval": int(minutes) * 60}
    return out


def cron_lines(cfg):
    out = []
    for name, job in jobs(cfg).items():
        cmd = f"cd '{ROOT}' && " + " ".join(f"'{a}'" for a in job["ProgramArguments"])
        when = [f"*/{job['StartInterval'] // 60} * * * *"] if name == "links" else [f"{t['Minute']} {t['Hour']} * * *" for t in job["StartCalendarInterval"]]
        out += [f"{w} {cmd}" for w in when]
    return out


def _launchctl(*args):
    return subprocess.run(["launchctl", *args], capture_output=True, text=True)


def apply(cfg, folder=Path.home() / "Library/LaunchAgents"):
    """Make launchd match config.yaml. Only touches this app's own two entries."""
    want, me = jobs(cfg), f"gui/{os.getuid()}"
    (ROOT / "data").mkdir(exist_ok=True)
    folder.mkdir(parents=True, exist_ok=True)
    for name, label in LABELS.items():
        path = folder / f"{label}.plist"
        _launchctl("bootout", f"{me}/{label}")               # an error only means that it was not on
        path.unlink(missing_ok=True)
        if name in want:
            path.write_bytes(plistlib.dumps({"Label": label, **want[name]}))
            r = _launchctl("bootstrap", me, str(path))
            if r.returncode:
                raise RuntimeError(f"macOS did not accept the schedule: {r.stderr.strip()}")


def is_on(name):
    return _launchctl("print", f"gui/{os.getuid()}/{LABELS[name]}").returncode == 0


def command(cfg, words):
    """The --schedule command. Returns the text to show."""
    word = words[0].lower() if words else ""
    if word == "off":
        cfg["schedule"] = {}
    elif words and word != "on":
        cfg.setdefault("schedule", {})["times"] = parse(words)
        set_value("times", "[" + ", ".join(f'"{t}"' for t in times(cfg)) + "]")
    if sys.platform != "darwin":
        lines = cron_lines(cfg)
        return "Add these lines with 'crontab -e' (and remove older ones of this app):\n" + "\n".join(lines) if lines else "Remove this app's lines with 'crontab -e'."
    if words:
        apply(cfg)
    runs, minutes = times(cfg), (cfg.get("schedule") or {}).get("links_every_minutes")
    return "\n".join([
        f"Daily runs:  {'on, at ' + ', '.join(runs) if is_on('runs') else 'off'}",
        f"Link check:  {f'on, every {minutes} minutes' if is_on('links') else 'off'}",
        "Runs start while this Mac is awake. A missed run starts when it wakes up."])
