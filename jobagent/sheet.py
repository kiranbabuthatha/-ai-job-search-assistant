"""The job sheet: headers, one row per job, and never overwriting your edits.

Tabs: the main tab holds jobs you still need to apply for. Tick "Done" (or change Status) and the row moves to
Applied or Skipped. The Google script in google_script/ does that at once, tidy() does it for rows the script missed.
"Add Links" is where you paste jobs you found yourself, "Companies" is where you list career pages to watch.

How your edits are recognised: the local database keeps the last value this app wrote in every cell.
If the sheet now shows something else, you changed it, so that cell is left alone from then on.
Rows you delete are not added again.
"""
import re
import time
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime

from . import sheet_design

COLUMNS = ["Done", "Job Role", "Job Link", "Place", "Job Type", "Package", "About Company Role", "Products Supported",
           "New Resume Link", "New Cover Letter Link", "Match Score", "Gaps", "Status", "Date Found", "Job ID",
           "Applied Date", "Notes", "Region"]
YOURS = {"Done", "Applied Date", "Notes"}      # yours: the app only sets them when a row moves
APPLIED, SKIPPED, ADD, COMPANIES, RUNS_TAB = "Applied", "Skipped", "Add Links", "Companies", "Runs"
SENT = ["Applied", "Interview", "Rejected"]
ADD_COLUMNS = ["Job Link (paste here)", "Job Text (only if Result asks for it)", "Result (filled by the app)", "Checked"]
COMPANY_COLUMNS = ["Company", "Career Page Link (paste here)", "Result (filled by the app)", "Checked", "Last New Job"]
STATUSES = ["New", "Ready to Apply", "Needs Review", "Applied", "Interview", "Rejected", "Skipped"]
RUNS = ["Started", "Result", "Jobs found", "New after filters", "Scored", "Documents", "Problems", "Tokens in", "Tokens out"]
LINKS = {"Job Link": "Open job", "New Resume Link": "CV", "New Cover Letter Link": "Cover letter"}      # shown as short clickable words


def letter(i):
    return chr(ord("A") + i)


def link(url, label):
    """A clickable word. None if the address could break out of the formula, then it is written as plain text."""
    return f'=HYPERLINK("{url}","{label}")' if re.fullmatch(r'https?://[^\s"]+', str(url)) else None


def destination(tab, done, status):
    """Where a row belongs: APPLIED, SKIPPED, "" for the main tab, or None if it can stay. The Google script has the same rules."""
    if tab == APPLIED:
        if status == SKIPPED:
            return SKIPPED
        return "" if done is False or status not in SENT + [""] else None
    if done is True or status in SENT:
        return APPLIED
    if tab == SKIPPED:
        return "" if status not in (SKIPPED, "") else None
    return SKIPPED if status == SKIPPED else None


def open_status(row):
    """The status of a job that comes back to the main tab."""
    return row["Status"] if row["Status"] in ("New", "Ready to Apply", "Needs Review") else \
        "Needs Review" if "CHECK:" in row["Gaps"] else "Ready to Apply" if row["New Resume Link"] else "New"


@dataclass
class Entry:
    """One row of the Add Links tab."""
    row: int
    link: str
    text: str
    result: str


@dataclass
class Company:
    """One row of the Companies tab."""
    name: str
    link: str
    result: str


def address(cell):
    m = re.match(r'=HYPERLINK\("([^"]+)"', cell)
    return m[1] if m else cell


class JobSheet:
    def __init__(self, google, cfg, store):
        self.g, self.store, self.ids = google, store, {}
        self.id, self.tab = cfg["google"]["sheet_id"], cfg["google"]["sheet_tab"]
        self.view = f"{cfg['candidate']['home_country']} first, best score"

    def prepare(self):
        """Tabs, headers, status dropdown and filter view. Safe to repeat."""
        rows = self.g.read(self.id, self.tab, "1:1")
        if rows and rows[0][:len(COLUMNS)] == COLUMNS[1:]:      # a sheet from before the Done column
            sid = next(t for t in self.g.tabs(self.id) if t["properties"]["title"] == self.tab)["properties"]["sheetId"]
            self.g.batch(self.id, [{"insertDimension": {"range": {"sheetId": sid, "dimension": "COLUMNS", "startIndex": 0, "endIndex": 1}, "inheritFromBefore": False}}])
            self.g.write(self.id, [(f"'{self.tab}'!A1", [["Done"]])])
            rows = self.g.read(self.id, self.tab, "1:1")
        if not rows or not any(rows[0]):
            self.g.write(self.id, [(f"'{self.tab}'!A1", [COLUMNS])])
        elif rows[0][:len(COLUMNS)] != COLUMNS:
            raise ValueError("The sheet's first row is not the expected header. Nothing was written.")
        tabs = self.g.tabs(self.id)
        main = next(t for t in tabs if t["properties"]["title"] == self.tab)
        sid, req = main["properties"]["sheetId"], []
        if self.view not in [v.get("title") for v in main.get("filterViews", [])]:
            col = COLUMNS.index
            req += [
                {"addFilterView": {"filter": {"title": self.view, "range": {"sheetId": sid, "startRowIndex": 0, "startColumnIndex": 0, "endColumnIndex": len(COLUMNS)},
                                              "sortSpecs": [{"dimensionIndex": col("Region"), "sortOrder": "ASCENDING"}, {"dimensionIndex": col("Match Score"), "sortOrder": "DESCENDING"}]}}},
            ]
        heads = {ADD: ADD_COLUMNS, COMPANIES: COMPANY_COLUMNS, APPLIED: COLUMNS, SKIPPED: COLUMNS, RUNS_TAB: RUNS}
        have = [t["properties"]["title"] for t in tabs]
        new = [t for t in heads if t not in have]
        req += [{"addSheet": {"properties": {"title": t, "index": 1 + list(heads).index(t)}}} for t in new]
        if req:
            self.g.batch(self.id, req)
        for t in new:
            self.g.write(self.id, [(f"'{t}'!A1", [heads[t]])])
        for t in (APPLIED, SKIPPED):                        # rows are moved by position, so the columns must match
            if t not in new and self.g.read(self.id, t, "1:1")[:1] != [COLUMNS]:
                raise ValueError(f"The first row of the {t} tab was changed. Nothing was written.")
        self.watching = COMPANIES in new or self.g.read(self.id, COMPANIES, "1:1")[:1] == [COMPANY_COLUMNS]      # else it is a tab of your own: left alone
        self.design()

    def sheet_ids(self):
        """{tab name: its number}. Read once per run, tabs do not change in between."""
        if not self.ids:
            self.ids = {t["properties"]["title"]: t["properties"]["sheetId"] for t in self.g.tabs(self.id)}
        return self.ids

    def design(self):
        """Widths, colours and short links. Done once per design version, so your own later formatting stays."""
        done = self.store.get("sheet_design") or {"version": 0, "rules": {}}
        if done["version"] == sheet_design.VERSION:
            if self.watching and COMPANIES not in done["rules"]:       # a tab that is newer than the last design
                requests, done["rules"][COMPANIES] = sheet_design.company_tab(self.sheet_ids()[COMPANIES])
                self.g.batch(self.id, requests)
                self.store.put("sheet_design", done)
            return
        ids = self.sheet_ids()
        old = done["rules"] if isinstance(done["rules"], dict) else {self.tab: done["rules"]}
        requests, rules = [], {}
        for t in (self.tab, APPLIED, SKIPPED):
            more, rules[t] = sheet_design.job_tab(ids[t], COLUMNS, STATUSES, old.get(t, 0))
            requests += more
        more, rules[ADD] = sheet_design.add_tab(ids[ADD], old.get(ADD, 0))
        if self.watching:
            extra, rules[COMPANIES] = sheet_design.company_tab(ids[COMPANIES], old.get(COMPANIES, 0))
            more += extra
        self.g.batch(self.id, requests + more + sheet_design.runs_tab(ids[RUNS_TAB]))
        self._boxes(self.tab, 2, len(self.g.read(self.id, self.tab)))
        plain = []                                          # links written by an older version as a long address
        for n, r in enumerate(self.g.read(self.id, self.tab, formulas=True)[1:], start=2):
            row = dict(zip(COLUMNS, [str(v) for v in r] + [""] * len(COLUMNS)))
            last = self._written(row["Job ID"])
            plain += [(n, {c: row[c]}) for c in LINKS if row[c].startswith("http") and row[c] == last.get(c)]
        for n, values in plain:
            self._put(n, values)
        self.store.put("sheet_design", {"version": sheet_design.VERSION, "rules": rules})

    def _boxes(self, tab, first, last):
        """Tick boxes in the Done column, only on rows that hold a job."""
        if last >= first:
            self.g.batch(self.id, [{"setDataValidation": {"range": {"sheetId": self.sheet_ids()[tab], "startRowIndex": first - 1, "endRowIndex": last,
                                                                    "startColumnIndex": 0, "endColumnIndex": 1},
                                                          "rule": {"condition": {"type": "BOOLEAN"}, "strict": True}}}])

    def _put(self, number, values):
        cell = lambda c: f"'{self.tab}'!{letter(COLUMNS.index(c))}{number}"
        formulas = {c: link(v, LINKS[c]) for c, v in values.items() if c in LINKS and link(v, LINKS[c])}
        self.g.write(self.id, [(cell(c), [[v]]) for c, v in values.items() if c not in formulas])
        self.g.write(self.id, [(cell(c), [[f]]) for c, f in formulas.items()], formulas=True)

    def sort(self):
        """Home country first, then best score. Whole rows move, so your notes stay with their job."""
        sid = self.sheet_ids()[self.tab]
        self.g.batch(self.id, [{"sortRange": {"range": {"sheetId": sid, "startRowIndex": 1, "startColumnIndex": 0}, "sortSpecs": [
            {"dimensionIndex": COLUMNS.index("Region"), "sortOrder": "ASCENDING"}, {"dimensionIndex": COLUMNS.index("Match Score"), "sortOrder": "DESCENDING"}]}}])

    def rows(self, tab=None):
        """{job_id: (row number, {column: value})} as the sheet looks now, including your edits."""
        out = {}
        for n, r in enumerate(self.g.read(self.id, tab or self.tab, formulas=True)[1:], start=2):
            row = dict(zip(COLUMNS, [str(v) for v in r] + [""] * len(COLUMNS)))
            row.update({c: address(row[c]) for c in LINKS})
            if row["Job ID"]:
                out.setdefault(row["Job ID"], (n, row))
        return out

    def _written(self, job_id):
        return {r["col"]: r["value"] for r in self.store.q("SELECT col, value FROM cells WHERE job_id=?", job_id)}

    def upsert(self, job_id, values):
        """Add or update one job. Returns 'added', 'updated', 'unchanged' or 'deleted by you'."""
        values = {k: v for k, v in values.items() if k in COLUMNS and k not in YOURS}
        before, last = self.rows(), self._written(job_id)
        existing = before.get(job_id)
        if not existing:
            if last:
                return "moved or deleted by you"
            values |= {"Job ID": job_id, "Done": False}
            number = max(len(self.g.read(self.id, self.tab)), 1) + 1      # first free row, so nothing is overwritten
            self.g.write(self.id, [(f"'{self.tab}'!A{number}", [["" if c in LINKS else values.get(c, "") for c in COLUMNS]])])
            self._put(number, {c: v for c, v in values.items() if c in LINKS and v})
            self._boxes(self.tab, number, number)
            self._remember(job_id, {c: v for c, v in values.items() if c not in YOURS})
            return "added"
        number, now = existing
        change = {c: v for c, v in values.items() if c != "Job ID" and now[c] == last.get(c, "") and now[c] != str(v)}
        if not change:
            return "unchanged"
        self._put(number, change)
        self._settle(job_id, number, change, before)
        self._remember(job_id, change)
        return "updated"

    def _settle(self, job_id, number, change, before):
        """You ticked a job in the very second we wrote, so rows moved up: give the neighbour its values back, then write to the right row."""
        now = self.rows()
        if now.get(job_id, (0,))[0] == number:
            return
        neighbour = next((i for i, (n, _) in now.items() if n == number), None)
        old = before[neighbour][1] if neighbour in before else {}
        value = lambda c: int(old[c]) if c == "Match Score" and old.get(c, "").isdigit() else old.get(c, "")
        self._put(number, {c: value(c) for c in change})
        if job_id in now:
            self._put(now[job_id][0], change)

    # Rows that move between the tabs ------------------------------------------
    def _out_of_place(self):
        found = []
        for tab in (self.tab, APPLIED, SKIPPED):
            for n, r in enumerate(self.g.read(self.id, tab, formulas=True)[1:], start=2):
                r = r + [""] * (len(COLUMNS) - len(r))
                row = dict(zip(COLUMNS, r))
                to = destination(tab, row["Done"], row["Status"]) if row["Job Role"] else None
                if to is not None:
                    found.append((tab, n, to or self.tab, r))
        return found

    def tidy(self, wait=8):
        """Move rows the Google script missed. The script gets a few seconds first, so the two never move the same row."""
        if not self._out_of_place():
            return 0
        time.sleep(wait)
        found, ids, added = self._out_of_place(), self.sheet_ids(), Counter()
        for tab, n, to, r in reversed(found):               # bottom up, so row numbers above stay right
            n += added[tab]                                 # rows that arrived at the top of this tab meanwhile
            added[to] += 1
            row, width = dict(zip(COLUMNS, r)), len(COLUMNS)
            col = COLUMNS.index
            back = to == self.tab
            status = open_status(row) if back else SKIPPED if to == SKIPPED else row["Status"] if row["Status"] in SENT else "Applied"
            today = {"userEnteredValue": {"numberValue": (date.today() - date(1899, 12, 30)).days}, "userEnteredFormat": {"numberFormat": {"type": "DATE", "pattern": "yyyy-mm-dd"}}}

            def put(column, cell, fields="userEnteredValue"):
                return {"updateCells": {"start": {"sheetId": ids[to], "rowIndex": 1, "columnIndex": col(column)}, "rows": [{"values": [cell]}], "fields": fields}}
            request = [
                {"insertDimension": {"range": {"sheetId": ids[to], "dimension": "ROWS", "startIndex": 1, "endIndex": 2}, "inheritFromBefore": False}},
                {"copyPaste": {"source": {"sheetId": ids[tab], "startRowIndex": n - 1, "endRowIndex": n, "startColumnIndex": 0, "endColumnIndex": width},
                               "destination": {"sheetId": ids[to], "startRowIndex": 1, "endRowIndex": 2, "startColumnIndex": 0, "endColumnIndex": width}, "pasteType": "PASTE_NORMAL"}},
                put("Done", {"userEnteredValue": {"boolValue": to == APPLIED}}),
                put("Status", {"userEnteredValue": {"stringValue": status}})]
            if to == APPLIED and row["Applied Date"] == "":
                request.append(put("Applied Date", today, "userEnteredValue,userEnteredFormat.numberFormat"))
            elif to != APPLIED:
                request.append(put("Applied Date", {}))
            request.append({"deleteDimension": {"range": {"sheetId": ids[tab], "dimension": "ROWS", "startIndex": n - 1, "endIndex": n}}})
            self.g.batch(self.id, request)                  # one request: Google does all of it or nothing
        if any(to == self.tab for _, _, to, _ in found):
            self.sort()
        return len(found)

    def homes(self):
        """{job_id: tab} for every job in the three job tabs."""
        return {i: t for t in (SKIPPED, APPLIED, self.tab) for i in self.rows(t)}

    # The Add Links tab ----------------------------------------------------------
    def entries(self):
        """Every link in the tab. Text pasted without opening the cell first lands in many rows: they are joined again."""
        cells, links = self.g.read(self.id, ADD), self.g.addresses(self.id, ADD)
        out = []
        for n in range(1, max(len(cells), len(links))):
            r = (cells[n] if n < len(cells) else []) + [""] * 4
            url = (links[n] if n < len(links) else "").strip()
            if url:
                out.append(Entry(n + 1, url, str(r[1]), str(r[2])))
            elif r[1] and out:
                out[-1].text += "\n" + str(r[1])
        return out

    def new_links(self):
        """Rows without an answer yet, or with the text that an earlier answer asked for."""
        return [e for e in self.entries() if not e.result or e.result.startswith("Waiting") or e.result.startswith("Paste") and e.text.strip()]

    def answer(self, entry, text):
        """Write the result next to its link, wherever that row is now."""
        if text == entry.result:
            return
        same = [e.row for e in self.entries() if (e.link, e.result) == (entry.link, entry.result)]
        n = entry.row if entry.row in same else next(iter(same), None)
        if n:
            self.g.write(self.id, [(f"'{ADD}'!C{n}", [[text, datetime.now().strftime("%Y-%m-%d %H:%M")]])])

    # The Companies tab ----------------------------------------------------------
    def companies(self):
        """Every row with a name or a link, as the tab looks now."""
        if not self.watching:
            return []
        cells, links = self.g.read(self.id, COMPANIES), self.g.addresses(self.id, COMPANIES, "B")
        rows = [((cells[n] if n < len(cells) else []) + [""] * 3, links[n] if n < len(links) else "") for n in range(1, max(len(cells), len(links)))]
        return [Company(str(r[0]).strip(), url.strip(), str(r[2])) for r, url in rows]

    def answer_companies(self, answers):
        """answers: {(name, link): (result, day of the last new job)}. Rows are looked up again, you may have moved them meanwhile."""
        now, out = datetime.now().strftime("%Y-%m-%d %H:%M"), []
        for n, c in enumerate(self.companies(), start=2):
            if (c.name, c.link) in answers:
                result, new = answers[c.name, c.link]
                out.append((f"'{COMPANIES}'!C{n}", [[result, now, new]]))
        self.g.write(self.id, out)

    def _remember(self, job_id, values):
        for c, v in values.items():
            self.store.q("INSERT OR REPLACE INTO cells VALUES(?,?,?)", job_id, c, str(v))

    def log_run(self, values):
        number = len(self.g.read(self.id, RUNS_TAB)) + 1
        self.g.write(self.id, [(f"'{RUNS_TAB}'!A{number}", [[values.get(c, "") for c in RUNS]])])


def package(job):
    return f"Mentioned: {job.salary}" if job.salary else "Not mentioned"


def job_type(job):
    text = f"{job.title}\n{job.location}\n{job.description}".lower()
    if job.hybrid or "hybrid" in text or "home office" in text and "days" in text:
        return "Hybrid"
    if job.remote:
        return "Remote"
    return "On site" if any(w in text for w in ("on-site", "onsite", "on site", "vor ort", "in-office", "in the office")) else "Not mentioned"


def gap_lines(gaps):
    """One line per gap, first sentence only. The full text is in job_notes.md."""
    return "\n".join("• " + re.split(r"(?<=[a-z)])\. (?=[A-Z])", g.strip())[0].rstrip(".") for g in gaps) or "None found"


def region(job, me):
    home, city = me["home_country"], me["home_city"]
    return {1: f"1 {home} ({city} or remote)" if city else f"1 {home} (remote)", 2: f"2 {home}", 3: "3 Remote in Europe"}.get(job.tier, "4 Other countries")


def row_values(job, result, about, products, me, status="New"):
    place = job.location.strip(" ,") or job.country
    if job.country not in ("Unknown", "Europe") and job.country.lower() not in place.lower():
        place = f"{place}, {job.country}"
    if place.lower() == "remote":
        place = "Remote, Europe"
    return {"Job Role": f"{job.title}\n{job.company}", "Job Link": job.url, "Place": place, "Job Type": job_type(job), "Package": package(job),
            "About Company Role": about, "Products Supported": products or "Not stated", "Match Score": result["score"],
            "Gaps": gap_lines(result["gaps"] + job.flags), "Status": status, "Date Found": datetime.now().date().isoformat(),
            "Region": region(job, me)}
