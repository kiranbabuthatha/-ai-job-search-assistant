"""Find jobs, score them, and prepare applications for review. It never applies or contacts anyone.

  python run.py                  full run
  python run.py --dry-run        find and score only, nothing is written to Google
  python run.py --local          also write documents, but only to output/, not to Google
  python run.py --limit 2        at most 2 document sets in this run
  python run.py --profile PRODUCT_ANALYST
  python run.py --links          only read the Add Links tab and move finished rows (no search, no documents)

Set up, once:
  python run.py --init                       create your private config.yaml and .env
  python run.py --import-resume my_cv.pdf    copy your resume into templates/ (PDF, DOCX or text)
  python run.py --preview                    show your base resumes as PDFs
  python run.py --setup                      connect Google
  python run.py --check                      test the language model, the browser, the resume and Google

Run by itself every day:
  python run.py --schedule                   show what is on
  python run.py --schedule 2                 two runs a day, spread between 08:00 and 18:00
  python run.py --schedule 07:30 12:00       exactly these times
  python run.py --schedule off               everything off (on: back on)
"""
import argparse
import fcntl
import logging
import os
import shutil
import socket
import subprocess
import sys
import time
from datetime import date
from pathlib import Path

from jobagent import schedule, setup
from jobagent.config import ROOT, Config, set_value
from jobagent.google_api import Google, SetupNeeded, login
from jobagent.llm import LimitReached, LLMError, LLMSetup
from jobagent.pipeline import Run, notify
from jobagent.store import Store


def connect(cfg):
    """The --setup command: sign in to Google, create what is missing, and test the access."""
    try:
        try:
            google = Google(cfg)
            bad = any("--setup again" in v for v in google.check_access().values())
        except SetupNeeded:                                 # no login yet, or no longer valid
            bad = True
        if bad:
            google = Google(cfg, login(cfg))
        for key, value in google.create_missing().items():
            set_value(key, value)
            cfg["google"][key] = value
            print(f"created {key}: {value}")
        access = google.check_access()
    except SetupNeeded as e:
        print(e)
        return 1
    for name, reason in access.items():
        print(f"PROBLEM {name}: {reason}" if reason else f"OK      {name}")
    return 1 if any(access.values()) else 0


def stay_awake():
    """macOS: no idle sleep while this run works. A closed lid still sends the Mac to sleep."""
    if shutil.which("caffeinate"):
        subprocess.Popen(["caffeinate", "-i", "-w", str(os.getpid())])


def wait_for_network(minutes=3):
    """A run that starts when the computer wakes up is often faster than the Wi-Fi."""
    for _ in range(minutes * 12):
        try:
            return socket.getaddrinfo("sheets.googleapis.com", 443)
        except OSError:
            time.sleep(5)


def main():
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument("--dry-run", action="store_true")
    a.add_argument("--local", action="store_true")
    a.add_argument("--limit", type=int)
    a.add_argument("--profile")
    a.add_argument("--links", action="store_true")
    a.add_argument("--init", action="store_true")
    a.add_argument("--import-resume", metavar="FILE")
    a.add_argument("--preview", action="store_true")
    a.add_argument("--setup", action="store_true")
    a.add_argument("--check", action="store_true")
    a.add_argument("--schedule", nargs="*", metavar="TIMES")
    a.add_argument("--scheduled", action="store_true", help="used by the daily schedule: show a desktop notification on problems")
    args = a.parse_args()
    resume_file = Path(args.import_resume).expanduser().resolve() if args.import_resume else None
    os.chdir(ROOT)
    if args.init:
        return setup.init()
    cfg = Config()
    if args.profile and args.profile not in cfg["profiles"]:
        a.error(f"--profile must be one of: {', '.join(cfg['profiles'])}")
    for d in setup.FOLDERS:
        (ROOT / d).mkdir(exist_ok=True)
    if args.schedule is not None:
        try:
            print(schedule.command(cfg, args.schedule))
            return 0
        except (ValueError, RuntimeError) as e:
            print(e)
            return 1
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", datefmt="%H:%M:%S",
                        handlers=[logging.StreamHandler(), logging.FileHandler(ROOT / "data/run.log")])
    logging.getLogger("googleapiclient").setLevel(logging.ERROR)
    logging.getLogger("google_auth_oauthlib").setLevel(logging.WARNING)      # it would log the login code
    if args.setup:
        return connect(cfg)
    if args.preview:
        return setup.preview(cfg)
    if args.check:
        return setup.check(cfg, Store())
    if resume_file:
        if not resume_file.exists():
            print(f"File not found: {resume_file}")
            return 1
        try:
            return setup.import_resume(cfg, Store(), resume_file, args.profile or next(iter(cfg["profiles"])))
        except (LLMError, LimitReached) as e:
            print(e)
            return 1
    if args.scheduled and not args.links:
        stay_awake()
        wait_for_network()
    lock = open(ROOT / "data/run.lock", "w")
    for wait in range(1 if args.links else 60):             # a full run waits up to 5 minutes for a link check to finish
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            break
        except BlockingIOError:
            time.sleep(0 if args.links else 5)
    else:
        print("Another run is still active.")
        return 0 if args.links else 1
    store = Store()
    try:
        run = Run(cfg, store, dry=args.dry_run, local=args.local, limit=args.limit, profile=args.profile)
        run.links_only() if args.links else run.go()
    except (SetupNeeded, LLMSetup) as e:
        print(e)
        if args.scheduled and store.get("setup_notice") != date.today().isoformat():      # once a day is enough
            store.put("setup_notice", date.today().isoformat())
            notify(str(e))
        return 1
    except Exception as e:
        logging.exception("run failed")
        if args.scheduled and not args.links:               # the link check simply tries again in 15 minutes
            notify(f"Run failed: {e}")
        return 1
    if args.scheduled and run.problems:
        notify(f"{len(run.problems)} problems: {run.problems[0]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
