"""Google Drive and Sheets access.

Scope: drive.file only. It covers just the files you pick in Google's own file picker during setup
(new sheet, output folder, old tracker) plus files this app creates. The app cannot see anything else.
Google has no read-only version of this per-file scope, so _writable() blocks writes to the old tracker.
"""
import json
import os
import re
from pathlib import Path

from google.auth.exceptions import RefreshError
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

from .config import ROOT

SCOPES = ["https://www.googleapis.com/auth/drive.file"]
SECRETS = ROOT / "secrets"
TOKEN = ROOT / "secrets/google_token.json"
FOLDER = "application/vnd.google-apps.folder"
PATIENT = 7        # Google allows 60 sheet reads a minute. Each retry waits longer, together over a minute.
MIME = {".pdf": "application/pdf", ".md": "text/markdown",
        ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document"}


FILES = ("sheet_id", "drive_folder_id", "old_tracker_id")      # the last one is optional


class SetupNeeded(Exception):
    pass


def client_file(folder=SECRETS):
    """The downloaded Desktop-app client file, whatever its name. Web clients (as n8n uses) cannot log in from an app on your computer."""
    files = sorted(folder.glob("*.json"), key=lambda f: f.stat().st_mtime, reverse=True)
    kinds = {f: next(iter(json.loads(f.read_text())), "") for f in files if f.name != TOKEN.name}
    for f, kind in kinds.items():
        if kind == "installed":
            return f
    if "web" in kinds.values():
        raise SetupNeeded("The file in secrets/ is a 'Web application' client. Google needs a 'Desktop app' client here: "
                          "create one (README, Google setup) and save its JSON file in secrets/ as well.")
    raise SetupNeeded("No Google client file in secrets/ yet (README, Google setup).")


def login(cfg):
    """Interactive, once: opens the browser, you sign in and pick your files. Without files in config.yaml there is nothing to pick."""
    ids = [cfg["google"][k] for k in FILES if cfg["google"].get(k)]
    flow = InstalledAppFlow.from_client_secrets_file(str(client_file()), SCOPES)
    pick = {"trigger_onepick": "true", "allow_multiple": "true", "allow_folder_selection": "true", "file_ids": ",".join(ids)} if ids else {}
    creds = flow.run_local_server(port=0, prompt="consent", access_type="offline", **pick)
    TOKEN.write_text(creds.to_json())
    os.chmod(TOKEN, 0o600)
    return creds


def credentials():
    if not TOKEN.exists():
        raise SetupNeeded("Google is not connected yet. Run: python run.py --setup")
    creds = Credentials.from_authorized_user_file(str(TOKEN), SCOPES)
    if not creds.valid:
        try:
            creds.refresh(Request())
        except RefreshError as e:
            raise SetupNeeded(f"The Google login is no longer valid. Run: python run.py --setup ({str(e)[:120]})")
        TOKEN.write_text(creds.to_json())
    return creds


def access_problem(error):
    """Google's error in plain words."""
    off = re.search(r"Google (\w+) API has not been used in project (\d+)|(\w+)\.googleapis\.com/overview\?project=(\d+)", error)
    if off:
        api, project = (off[1] or off[3]).lower(), off[2] or off[4]
        return f"the {api.title()} API is switched off. Enable it: https://console.cloud.google.com/apis/library/{api}.googleapis.com?project={project}"
    if "404" in error or "notFound" in error:
        return "not selected in the file picker, run --setup again and tick it"
    return error[:200]


class Google:
    def __init__(self, cfg, creds=None):
        self.cfg = cfg["google"]
        creds = creds or credentials()
        self.drive = build("drive", "v3", credentials=creds, cache_discovery=False)
        self.sheets = build("sheets", "v4", credentials=creds, cache_discovery=False).spreadsheets()

    def _writable(self, file_id):
        if file_id == self.cfg.get("old_tracker_id"):
            raise PermissionError("The old tracker is read-only for this app.")
        return file_id

    def check_access(self):
        """{name: "" or the reason it failed} for your files, so setup can say exactly what is wrong."""
        out = {}
        for key in (k for k in FILES if self.cfg.get(k)):
            try:
                self.drive.files().get(fileId=self.cfg[key], fields="id").execute(num_retries=3)
                if key != "drive_folder_id":
                    self.sheets.get(spreadsheetId=self.cfg[key], fields="spreadsheetId").execute(num_retries=3)
                out[key] = ""
            except Exception as e:
                out[key] = access_problem(str(e))
        return out

    def create_missing(self):
        """A new sheet or output folder for everyone who has none yet. Returns {setting: new ID}."""
        new = {}
        if not self.cfg.get("sheet_id"):
            new["sheet_id"] = self.sheets.create(body={"properties": {"title": "Job applications"}, "sheets": [{"properties": {"title": self.cfg["sheet_tab"]}}]},
                                                 fields="spreadsheetId").execute(num_retries=3)["spreadsheetId"]
        if not self.cfg.get("drive_folder_id"):
            new["drive_folder_id"] = self.drive.files().create(body={"name": "Job applications", "mimeType": FOLDER}, fields="id").execute(num_retries=3)["id"]
        self.cfg.update(new)
        return new

    # Sheets
    def read(self, file_id, tab, cells="A:Z", formulas=False):
        return self.sheets.values().get(spreadsheetId=file_id, range=f"'{tab}'!{cells}",
                                        valueRenderOption="FORMULA" if formulas else "FORMATTED_VALUE").execute(num_retries=PATIENT).get("values", [])

    def write(self, file_id, updates, formulas=False):
        """updates: [(range, [[...]])]. RAW, so text from a job post can never become a formula.
        formulas=True is only for the links that sheet.link() builds from a checked address."""
        self._writable(file_id)
        if updates:
            self.sheets.values().batchUpdate(spreadsheetId=file_id, body={
                "valueInputOption": "USER_ENTERED" if formulas else "RAW", "data": [{"range": r, "values": v} for r, v in updates]}).execute(num_retries=PATIENT)

    def batch(self, file_id, requests):
        self._writable(file_id)
        return self.sheets.batchUpdate(spreadsheetId=file_id, body={"requests": requests}).execute(num_retries=PATIENT)

    def tabs(self, file_id):
        return self.sheets.get(spreadsheetId=file_id, fields="sheets(properties,filterViews,conditionalFormats)").execute(num_retries=PATIENT)["sheets"]

    def addresses(self, file_id, tab, column="A"):
        """One column as web addresses. A link copied from a page often shows a title, with the address behind it."""
        data = self.sheets.get(spreadsheetId=file_id, ranges=[f"'{tab}'!{column}:{column}"],
                               fields="sheets(data(rowData(values(formattedValue,hyperlink,chipRuns))))").execute(num_retries=PATIENT)
        out = []
        for r in data["sheets"][0]["data"][0].get("rowData", []):
            cell = (r.get("values") or [{}])[0]
            chip = next((c["chip"]["richLinkProperties"]["uri"] for c in cell.get("chipRuns", []) if c.get("chip", {}).get("richLinkProperties", {}).get("uri")), "")
            out.append(cell.get("hyperlink") or chip or cell.get("formattedValue", ""))
        return out

    # Drive
    def _find(self, parent, name):
        safe = name.replace("\\", "\\\\").replace("'", "\\'")
        r = self.drive.files().list(q=f"'{parent}' in parents and name='{safe}' and trashed=false", fields="files(id,webViewLink)").execute(num_retries=3)
        return r["files"][0] if r["files"] else None

    def folder(self, name):
        parent = self._writable(self.cfg["drive_folder_id"])
        return self._find(parent, name) or self.drive.files().create(
            body={"name": name, "mimeType": FOLDER, "parents": [parent]}, fields="id,webViewLink").execute(num_retries=3)

    def upload(self, path, folder_id):
        """Upload, or replace the file of the same name that an earlier run of this app made."""
        path = Path(path)
        media, old = MediaFileUpload(str(path), mimetype=MIME[path.suffix]), self._find(folder_id, path.name)
        if old:
            return self.drive.files().update(fileId=old["id"], media_body=media, fields="id,webViewLink").execute(num_retries=3)
        return self.drive.files().create(body={"name": path.name, "parents": [folder_id]}, media_body=media, fields="id,webViewLink").execute(num_retries=3)

    def applied_before(self):
        """(company, role) pairs from an older tracker sheet, if you have one."""
        if not self.cfg.get("old_tracker_id"):
            return []
        rows = self.read(self.cfg["old_tracker_id"], self.cfg["old_tracker_tab"])
        head = next((r for r in rows if "Extracted Company" in r), None)
        if not head:
            return []
        c, p = head.index("Extracted Company"), head.index("Extracted Position")
        return [(r[c], r[p]) for r in rows[rows.index(head) + 1:] if len(r) > max(c, p) and r[c]]
