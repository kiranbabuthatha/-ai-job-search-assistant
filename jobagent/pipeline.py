"""The run, step by step. Code decides everything except scoring, writing and reviewing."""
import json
import logging
import shutil
import subprocess
import traceback
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from datetime import date, datetime
from pathlib import Path

import yaml

from . import documents, filters, scorer, writer
from .config import ROOT
from .google_api import Google, SetupNeeded
from .llm import LLM, LimitReached, LLMSetup
from .models import Job
from .sheet import APPLIED, SKIPPED, JobSheet, row_values
from .sources import arbeitnow, boards, careers, inbox, links, websearch

log = logging.getLogger("jobs")
STOP = {"Applied", "Interview", "Rejected", "Skipped"}     # you decided: no documents for these
READ_PER_COMPANY = 15                                      # new job pages read per company in one run


@dataclass
class Visit:
    """What one row of the Companies tab brought today."""
    row: object
    url: str
    jobs: list = field(default_factory=list)
    boards: list = field(default_factory=list)
    notes: list = field(default_factory=list)
    problem: str = ""                                       # the page itself could not be read


class Run:
    def __init__(self, cfg, store, dry=False, local=False, limit=None, profile=None):
        self.cfg, self.store, self.dry, self.local, self.limit, self.only = cfg, store, dry, local, limit, profile
        self.id = datetime.now().strftime("%Y-%m-%d %H:%M")
        self.llm = LLM(store, self.id, cfg)
        filters.add_places(cfg.get("places"))
        self.problems, self.counts, self.llm_ok = [], Counter(), True
        self.dropped, self.own_boards = [], set()

    def problem(self, text):
        log.warning(text)
        self.problems.append(text)

    # 1. Fetch ----------------------------------------------------------------
    def wanted(self, title):
        p = self.cfg.profile_for(title)
        return p is not None and self.only in (None, p)

    def discover(self):
        """Once per day: let the model search the web for company job boards we do not know yet."""
        today = date.today().isoformat()
        if not self.cfg["sources"]["web_search"] or not self.llm.can_search or self.store.get("web_search_day") == today:
            return
        queries = [q for p, v in self.cfg["profiles"].items() if self.only in (None, p) for q in v["searches"]]
        try:
            found = websearch.discover(self.llm, self.cfg["llm"]["fast_model"], queries)
            for kind, name in found:
                self.store.q("INSERT OR IGNORE INTO boards VALUES(?,?,?,0)", kind, name, today)
            self.store.put("web_search_day", today)
            log.info("web search: %d job boards in the results", len(found))
        except LLMSetup:
            raise
        except LimitReached as e:
            self.llm_ok = False
            self.problem(f"usage limit reached during web search: {e}")
        except Exception as e:
            self.problem(f"web search failed: {e}")

    def fetch(self):
        listed = {(k, str(n)) for k, names in yaml.safe_load((ROOT / "companies.yaml").read_text()).items() for n in names or []}
        skip = {(k, str(n).lower()) for k, n in (x.split(":") for x in self.cfg["sources"].get("skip_boards", []))}
        found = {(r["kind"], r["name"]) for r in self.store.q("SELECT * FROM boards WHERE fails < 3")}
        known = {(k, n.lower()) for k, n in listed}
        skip |= self.own_boards                             # already read for the Companies tab
        todo = sorted(b for b in listed | {b for b in found if (b[0], b[1].lower()) not in known} if (b[0], b[1].lower()) not in skip)

        def one(b):
            try:
                jobs = boards.list_board(*b, self.wanted)
                self.store_later.append(("UPDATE boards SET fails=0 WHERE kind=? AND name=?", *b))
                return jobs
            except Exception as e:
                self.store_later.append(("UPDATE boards SET fails=fails+1 WHERE kind=? AND name=?", *b))
                if b in listed:
                    self.problem(f"feed {b[0]}:{b[1]} failed: {str(e)[:120]}")
                return []

        def aggregator():
            try:
                return arbeitnow.fetch(self.wanted, self.cfg["sources"]["arbeitnow_pages"])
            except Exception as e:
                self.problem(f"Arbeitnow failed: {str(e)[:120]}")
                return []

        self.store_later = []
        with ThreadPoolExecutor(10) as pool:
            extra = pool.submit(aggregator)
            jobs = [j for r in pool.map(one, todo) for j in r] + extra.result()
        for sql, *args in self.store_later:                # SQLite is used from one thread only
            self.store.q(sql, *args)
        pasted, bad = inbox.fetch(self.wanted)
        for b in bad:
            self.problem(b)
        log.info("%d feeds read, %d jobs with a matching title", len(todo), len(jobs) + len(pasted))
        return pasted + jobs

    # 2. Filter ---------------------------------------------------------------
    def select(self, jobs, applied, note=True):
        keep, dropped = [], self.dropped
        for j in jobs:
            reason = "already applied" if filters.already_applied(j, applied) else filters.check(j, self.cfg)
            if reason:
                dropped.append((j, reason))
                self.counts["dropped"] += 1
            else:
                keep.append(j)
        keep = filters.dedupe(keep)
        out = self.remember(keep)
        if not note:
            return out
        (ROOT / "output").mkdir(exist_ok=True)
        (ROOT / "output/last_run_dropped.txt").write_text("\n".join(sorted(f"{r} | {j.company} | {j.title} | {j.location} | {j.url}" for j, r in dropped)))
        return out

    def known_jobs(self):
        return [(r["job_id"], Job(**json.loads(r["data"]))) for r in self.store.q("SELECT job_id, data FROM jobs")]

    def remember(self, jobs):
        """[(job_id, job)]. The same opening seen earlier keeps its first ID."""
        old, out = self.known_jobs(), []
        for j in jobs:
            jid = next((i for i, o in old if i == j.job_id or filters.same_job(o, j)), None)
            if jid is None:
                jid = j.job_id
                self.store.q("INSERT INTO jobs(job_id, data, first_seen, state) VALUES(?,?,?,'new')", jid, json.dumps(asdict(j)), date.today().isoformat())
                self.counts["new"] += 1
            else:
                self.store.q("UPDATE jobs SET data=? WHERE job_id=?", json.dumps(asdict(j)), jid)
            out.append((jid, j))
        return out

    # Links you paste ----------------------------------------------------------
    def ask(self, system, prompt, schema):
        return self.llm.ask("read link", self.cfg["llm"]["fast_model"], system, prompt, schema)

    def read_link(self, entry, applied):
        job = filters.notes_only(links.read(entry.link, entry.text, self.ask), self.cfg)
        if filters.already_applied(job, applied):
            job.flags.insert(0, "Your old tracker may already list this application")
        return job

    def add_links(self, sheet, applied):
        """Jobs from the Add Links tab. You chose them, so rules and score only add notes, they never drop the job."""
        entries = sheet.new_links()
        homes, ready = sheet.homes() if entries else {}, {}
        for e in entries:
            tries = f"link_tries:{e.link}"
            try:
                if not self.llm_ok:
                    raise LimitReached("waiting")
                job = self.read_link(e, applied)
                jid = next((i for i, o in self.known_jobs() if i == job.job_id or filters.same_job(o, job)), job.job_id)
                if jid in homes or jid in ready:
                    sheet.answer(e, {APPLIED: "Already applied, see the Applied tab", SKIPPED: "You skipped this job before, see the Skipped tab"}.get(homes.get(jid), "Already in your list"))
                    continue
                self.store.q("DELETE FROM cells WHERE job_id=?", jid)      # a row you once deleted may come back, you asked for it
                self.remember([job])
                ready[jid] = (e, job)
            except links.Answer as a:
                sheet.answer(e, str(a))
            except LLMSetup:
                raise                                       # not the page's fault: stop and say what to fix
            except LimitReached:
                self.llm_ok = False
                sheet.answer(e, "Waiting for your usage limit to reset")
            except Exception as err:
                n = (self.store.get(tries) or 0) + 1
                self.store.put(tries, n)
                log.warning("link %s failed (try %d): %s", e.link, n, str(err)[:200])
                sheet.answer(e, str(links.need_text("this page could not be read.")) if n >= 5 else "Waiting: the page did not answer, it is tried again")
        done = {jid: result for jid, _, result, _ in self.add_rows(self.score([(i, j) for i, (_, j) in ready.items()]), sheet)}
        for jid, (e, _) in ready.items():
            if jid in done:
                self.store.q("INSERT OR REPLACE INTO links VALUES(?,?,?)", jid, e.link, date.today().isoformat())
                sheet.answer(e, f"Added to your list, score {done[jid]['score']}")
            else:
                sheet.answer(e, "Waiting to be scored, it is tried again")
        return entries, done

    def linked(self):
        """Your own links that score high enough and have no documents yet. They come first when documents are written."""
        have = {r["job_id"]: json.loads(r["score_data"]) for r in self.store.q(
            "SELECT job_id, score_data FROM jobs WHERE score >= ? AND job_id IN (SELECT job_id FROM links) AND job_id NOT IN (SELECT job_id FROM docs)", self.cfg["scoring"]["threshold"])}
        return [(i, j, have[i]) for i, j in self.known_jobs() if i in have]

    # Companies you watch ------------------------------------------------------
    def visit(self, sheet, only_new=False):
        """The career pages in the Companies tab. Every full run reads all of them again, the quick check only new or changed links."""
        def is_new(v):
            return not v.row.result or v.row.result.startswith("Waiting") or bool(v.url) and self.store.get(f"company:{v.url}") is None

        def one(v):
            if not v.url:
                raise links.Answer("Paste the link of the career page")
            return careers.look(v.url, self.wanted)
        visits = [Visit(c, links.clean_url(c.link)) for c in sheet.companies() if c.name or c.link]
        visits = [v for v in visits if not only_new or is_new(v)]
        with ThreadPoolExecutor(4) as pool:
            looks = [pool.submit(one, v) for v in visits]
        for v, found in zip(visits, looks):
            state = self.store.get(f"company:{v.url}") or {"added": [], "new": "", "tries": 0}
            try:
                self.read_jobs(v, found.result())
                state["tries"] = 0
            except links.Gone:
                v.problem = "Can't open this page: it does not exist (any more). Check the link"
            except links.Answer as a:
                v.problem = f"Can't read this page: {a.why} Paste the link of the company's own job board, or check it yourself" if a.why else str(a)
            except LLMSetup:
                raise                                       # not the page's fault: stop and say what to fix
            except Exception as e:
                state["tries"] += 1
                log.warning("company %s failed (try %d): %s", v.url, state["tries"], str(e)[:200])
                v.problem = "Waiting: the page did not answer, it is tried again" if state["tries"] < 5 else \
                    "Can't open this page: it did not answer several times. Check the link, or paste the link of the company's own job board"
            if v.url:
                self.store.put(f"company:{v.url}", state)
        self.own_boards = {(k, n.lower()) for v in visits for k, n in v.boards}
        return visits

    def read_jobs(self, v, found):
        """Turn what the career page shows into complete jobs. Every job page is read only once."""
        v.jobs, v.boards, new = found.jobs, found.boards, 0
        for url in found.links:
            known = self.store.get(f"career:{url}")
            if known is None:
                new += 1
                if new > READ_PER_COMPANY:
                    v.notes.append("More jobs follow in the next run")
                    break
                try:
                    known = {"job": asdict(links.read(url, "", self.ask, v.row.name))}
                    known["job"]["source"] = "career page"
                except links.Answer as a:                   # closed, no single job, or not readable
                    known = {"why": a.why}
                except LLMSetup:
                    raise
                except LimitReached:
                    self.llm_ok = False
                    v.notes.append("Some jobs wait for your usage limit to reset")
                    break
                except Exception as e:
                    log.warning("job page %s failed: %s", url, str(e)[:200])
                    v.notes.append("Some job pages did not answer, they are tried again")
                    continue
                self.store.put(f"career:{url}", known)
            if "job" in known:
                v.jobs.append(Job(**known["job"]))
            elif known["why"]:
                v.notes.append(f"Can't be read, please open it yourself: {url}")
        if found.partial:
            v.notes.append("Only a part of the job list could be read. Search for your role on the page and paste that link")

    def fate(self, job, known, homes, main):
        """What happened to one job of a company you watch, in a few words."""
        reason = next((r for j, r in self.dropped if j is job), "")
        if reason and job.job_id not in homes:
            return {"already applied": reason, "title": "not added, the title fits none of your profiles"}.get(reason, f"not added, {reason}")
        jid = next((i for i, o in known if i == job.job_id or filters.same_job(o, job)), job.job_id)
        if jid in homes:
            return {main: "in your list", APPLIED: "already applied", SKIPPED: "you skipped it"}[homes[jid]]
        row, limit = self.store.q("SELECT score FROM jobs WHERE job_id=?", jid), self.cfg["scoring"]["threshold"]
        if not row or row[0]["score"] is None:
            return "waiting to be scored in the next run"
        if row[0]["score"] < limit:
            return f"not added, score {row[0]['score']} is below {limit}"
        return "you removed it from the list" if self.store.q("SELECT 1 FROM cells WHERE job_id=?", jid) else "waiting to be added in the next run"

    def report(self, sheet, visits):
        """The Result column of the Companies tab."""
        if not visits:
            return
        known, homes, answers = self.known_jobs(), sheet.homes(), {}
        for v in visits:
            fates = [(j, self.fate(j, known, homes, sheet.tab)) for j in v.jobs]
            lines = list(dict.fromkeys(f"• {j.title}: {what}" for j, what in fates))
            lines.sort(key=lambda t: not t.endswith("in your list"))
            count = f"{len(lines)} matching job{'s' if len(lines) > 1 else ''} open" if lines else "No matching jobs open right now"
            more = [f"… and {len(lines) - 8} more"] if len(lines) > 8 else []
            state = self.store.get(f"company:{v.url}") or {"added": [], "new": ""}
            added = {j.url for j, what in fates if what == "in your list"} - set(state["added"])
            if added:                                       # the day this company last brought a job into your list
                state |= {"added": sorted({*state["added"], *added}), "new": date.today().isoformat()}
                self.store.put(f"company:{v.url}", state)
            answers[v.row.name, v.row.link] = (v.problem or "\n".join([count, *lines[:8], *more, *dict.fromkeys(v.notes)]), state["new"])
        sheet.answer_companies(answers)

    def good(self, ranked):
        return [x for x in ranked if x[2]["score"] >= self.cfg["scoring"]["threshold"]]

    def links_only(self):
        """The quick check every 15 minutes: finished rows, new links and new companies. No search and no documents."""
        sheet = JobSheet(Google(self.cfg), self.cfg, self.store)
        sheet.prepare()
        moved = sheet.tidy()
        applied = [tuple(x) for x in self.store.get("applied") or []]
        entries, done = self.add_links(sheet, applied)
        visits = self.visit(sheet, only_new=True)
        found = [j for v in visits for j in v.jobs]
        rows = self.add_rows(self.good(self.score(self.select(found, applied, note=False))), sheet)
        self.report(sheet, visits)
        if self.counts["row added"]:
            sheet.sort()
        if entries or moved or visits:
            log.info("%d links and %d companies read, %d jobs added, %d rows moved", len(entries), len(visits), self.counts["row added"], moved)
        if done or rows or self.problems:
            use = self.llm.totals()
            sheet.log_run({"Started": self.id, "Result": "Links", "Jobs found": len(entries) + len(found), "New after filters": len(done) + len(rows), "Scored": self.counts["scored"], "Documents": 0,
                           "Problems": "; ".join(self.problems)[:1500], "Tokens in": sum(u["tin"] + u["cached"] for u in use), "Tokens out": sum(u["tout"] for u in use)})

    # 3. Score ----------------------------------------------------------------
    def score(self, jobs):
        done = {r["job_id"]: json.loads(r["score_data"]) for r in self.store.q("SELECT job_id, score_data FROM jobs WHERE score IS NOT NULL")}
        todo = sorted([(i, j) for i, j in jobs if i not in done], key=lambda x: x[1].tier)[:self.cfg["scoring"]["max_scored_per_run"]]
        size = self.cfg["scoring"]["batch_size"]
        groups = [g[n:n + size] for p in self.cfg["profiles"] for g in [[x for x in todo if x[1].profile == p]] for n in range(0, len(g), size)]
        for g in groups:
            if not self.llm_ok:
                break
            try:
                ids = {j.job_id: i for i, j in g}
                for k, r in scorer.score(self.llm, self.cfg, [j for _, j in g]).items():
                    self.store.q("UPDATE jobs SET score=?, score_data=?, state='scored' WHERE job_id=?", r["score"], json.dumps(r), ids[k])
                    done[ids[k]] = r
                    self.counts["scored"] += 1
            except LLMSetup:
                raise
            except LimitReached as e:
                self.llm_ok = False
                self.problem(f"usage limit reached while scoring, the rest waits for the next run: {e}")
            except Exception as e:
                self.problem(f"scoring failed for {len(g)} jobs: {str(e)[:200]}")
        ranked = [(i, j, done[i]) for i, j in jobs if i in done]
        return sorted(ranked, key=lambda x: (x[1].tier > 2, -x[2]["score"]))

    # 4. Sheet rows and documents ----------------------------------------------
    def describe(self, jid, job):
        text = self.store.get(f"about2:{jid}")
        if text is None:
            text = writer.describe(self.llm, self.cfg["llm"]["fast_model"], job, self.cfg["candidate"])
            self.store.put(f"about2:{jid}", text)
        return text

    def add_rows(self, good, sheet):
        """Every job at or above the threshold gets its row before any document is written."""
        rows = []
        for jid, job, result in good:
            try:
                about = self.describe(jid, job)
                values = row_values(job, result, about["about"], about["products"], self.cfg["candidate"])
                if sheet:
                    known = {r["col"] for r in self.store.q("SELECT col FROM cells WHERE job_id=?", jid)}
                    keep = {"Date Found"}
                    if self.store.q("SELECT 1 FROM docs WHERE job_id=?", jid):
                        keep |= {"Status", "Gaps"}          # set together with the documents, see publish()
                    self.counts[f"row {sheet.upsert(jid, {k: v for k, v in values.items() if k not in keep & known})}"] += 1
                rows.append((jid, job, result, values))
            except LLMSetup:
                raise
            except LimitReached as e:
                self.llm_ok = False
                self.problem(f"usage limit reached, remaining rows wait for the next run: {e}")
                break
            except Exception as e:
                self.problem(f"row for {job.company}, {job.title} failed: {str(e)[:200]}")
        return rows

    def publish(self, google, sheet, jid, folder, status, gaps):
        """Upload one job's files and put the links into its row."""
        up = {}
        target = google.folder(folder.name)
        for path in sorted(folder.iterdir()):
            if path.suffix in (".pdf", ".docx", ".md"):
                up[path.name] = google.upload(path, target["id"])["webViewLink"]
        cv = next(v for k, v in up.items() if k.endswith("_CV.pdf"))
        letter = next(v for k, v in up.items() if k.endswith("_CoverLetter.pdf"))
        sheet.upsert(jid, {"New Resume Link": cv, "New Cover Letter Link": letter, "Status": status, "Gaps": gaps})
        return cv, letter

    def publish_waiting(self, rows, sheet, google):
        """Documents written with --local, or before a failed upload, are uploaded now instead of being written again."""
        for jid, job, result, values in rows:
            d = self.store.q("SELECT * FROM docs WHERE job_id=? AND cv_link=''", jid)
            if d and Path(d[0]["folder"]).exists():
                try:
                    links = self.publish(google, sheet, jid, Path(d[0]["folder"]), d[0]["status"], values["Gaps"])
                    self.store.q("UPDATE docs SET cv_link=?, letter_link=? WHERE job_id=?", *links, jid)
                    log.info("uploaded: %s, %s", job.company, job.title)
                except Exception as e:
                    self.problem(f"upload for {job.company}, {job.title} failed: {str(e)[:200]}")

    def make_documents(self, rows, sheet, google):
        today, cap = date.today().isoformat(), self.cfg["scoring"]["max_documents_per_day"]
        made = self.store.q("SELECT d.job_id, j.data FROM docs d JOIN jobs j USING(job_id) WHERE d.day=?", today)
        companies = Counter(filters.norm(json.loads(m["data"])["company"]) for m in made)
        room = min(cap - len(made), self.limit if self.limit is not None else cap)
        for jid, job, result, values in rows:
            if room <= 0 or not self.llm_ok:
                break
            if self.store.q("SELECT 1 FROM docs WHERE job_id=?", jid) or companies[filters.norm(job.company)] >= self.cfg["scoring"]["max_per_company_per_day"]:
                continue
            row = values
            if sheet:                                       # read the row back: your edits win
                current = sheet.rows().get(jid)
                if not current or current[1]["Status"] in STOP:
                    continue
                row = current[1]
            try:
                out = documents.make(self.cfg, self.llm, self.store, job, result, row)
                self.store.q("INSERT OR REPLACE INTO docs VALUES(?,?,?,?,'','')", jid, today, out["status"], str(out["folder"]))
                if google:
                    gaps = values["Gaps"] + ("\nCHECK: " + "; ".join(out["problems"])[:600] if out["problems"] else "")
                    links = self.publish(google, sheet, jid, out["folder"], out["status"], gaps)
                    self.store.q("UPDATE docs SET cv_link=?, letter_link=? WHERE job_id=?", *links, jid)
                companies[filters.norm(job.company)] += 1
                self.counts["documents"] += 1
                room -= 1
                log.info("documents: %s, %s -> %s", job.company, job.title, out["status"])
            except LLMSetup:
                raise
            except LimitReached as e:
                self.llm_ok = False
                self.problem(f"usage limit reached, remaining documents wait for the next run: {e}")
            except Exception as e:
                log.debug(traceback.format_exc())
                self.problem(f"documents for {job.company}, {job.title} failed: {str(e)[:200]}")

    # All together --------------------------------------------------------------
    def go(self):
        google, sheet, visits = None, None, []
        applied = [tuple(x) for x in self.store.get("applied") or []]
        if not self.dry and not self.local:
            google = Google(self.cfg)
            sheet = JobSheet(google, self.cfg, self.store)
            sheet.prepare()
            applied = google.applied_before()
            self.store.put("applied", applied)
            sheet.tidy()
            self.add_links(sheet, applied)
            if not sheet.watching:
                self.problem("The first row of the Companies tab is not the app's own, so the tab is not read. Rename the tab, and the app makes a new one")
            elif not self.only:
                visits = self.visit(sheet)
        self.discover()
        jobs = [j for v in visits for j in v.jobs] + self.fetch()
        ranked = self.score(self.select(jobs, applied))
        good = self.good(ranked)
        if not self.dry:
            mine = self.linked()
            rows = self.add_rows(mine + [x for x in good if x[0] not in {i for i, *_ in mine}], sheet)
            if google:
                self.report(sheet, visits)
                self.publish_waiting(rows, sheet, google)
            if self.cfg["resumes_approved"]:
                self.make_documents(rows, sheet, google)
            else:
                self.problem("No documents written: resumes_approved is still false in config.yaml")
            if sheet and self.counts["row added"]:
                sheet.sort()
        self.summary(jobs, ranked, sheet)
        return ranked

    def summary(self, jobs, ranked, sheet):
        use = self.llm.totals()
        tin, tout = sum(u["tin"] + u["cached"] for u in use), sum(u["tout"] for u in use)
        c = self.counts
        print(f"\nRun {self.id}{' (dry run, nothing written to Google)' if self.dry else ''}")
        print(f"Found {len(jobs)} matching titles, dropped {c['dropped']} by rules, {c['new']} new, scored {c['scored']}, documents {c['documents']}")
        for jid, j, r in ranked:
            mark = "*" if r["score"] >= self.cfg["scoring"]["threshold"] else " "
            print(f"{mark}{r['score']:4}  {j.profile[:3]}  {j.company[:26]:26}  {j.title[:58]:58}  {j.location[:32]}")
        for u in use:
            print(f"tokens  {u['step']:17} {u['model']:18} calls {u['calls']:2}  in {u['tin'] + u['cached']:7}  out {u['tout']:6}")
        print(f"tokens  total: in {tin}, out {tout}")
        for p in self.problems:
            print("PROBLEM:", p)
        if sheet:
            sheet.log_run({"Started": self.id, "Result": "Problems" if self.problems else "OK", "Jobs found": len(jobs), "New after filters": c["new"],
                           "Scored": c["scored"], "Documents": c["documents"], "Problems": "; ".join(self.problems)[:1500], "Tokens in": tin, "Tokens out": tout})


def notify(text):
    """A desktop notification, so failures of scheduled runs are visible."""
    if shutil.which("osascript"):
        cmd = ["osascript", "-e", "on run argv", "-e", 'display notification (item 1 of argv) with title "Job search"', "-e", "end run", text[:200]]
    elif shutil.which("notify-send"):
        cmd = ["notify-send", "Job search", text[:200]]
    else:
        return
    subprocess.run(cmd, capture_output=True)


__all__ = ["Run", "SetupNeeded", "notify"]
