/**
 * Job search sheet: keeps the main tab a list of jobs you still need to apply for.
 *
 * Tick "Done" in the main tab      -> the row moves to "Applied", with today's date.
 * Set Status to "Skipped"          -> the row moves to "Skipped".
 * Untick "Done" in "Applied", or set Status back to "New" -> the row returns to the main tab.
 *
 * It only works inside this one spreadsheet. The app on your computer has the same rules as a backup (jobagent/sheet.py, destination()).
 *
 * @OnlyCurrentDoc
 */
const MAIN = 'Sheet1', APPLIED = 'Applied', SKIPPED = 'Skipped';
const SENT = ['Applied', 'Interview', 'Rejected'];
const OPEN = ['New', 'Ready to Apply', 'Needs Review'];

function onOpen() {
  SpreadsheetApp.getUi().createMenu('Jobs').addItem('Move finished jobs now', 'moveJobs').addToUi();
}

/** Google runs this after every edit. It acts only when Done or Status was changed in one of the three job tabs. */
function onEdit(e) {
  const sheet = e.range.getSheet();
  if (![MAIN, APPLIED, SKIPPED].includes(sheet.getName())) return;
  const col = columns(sheet), first = e.range.getColumn(), last = e.range.getLastColumn();
  if (['Done', 'Status'].some(name => col[name] >= first && col[name] <= last)) moveJobs();
}

/** Moves every row that is in the wrong tab. The lock makes quick clicks wait for each other. */
function moveJobs() {
  const lock = LockService.getDocumentLock();
  lock.waitLock(20000);
  try {
    [MAIN, APPLIED, SKIPPED].forEach(moveFrom);
    SpreadsheetApp.flush();
  } finally {
    lock.releaseLock();
  }
}

/** Where a row belongs, or null if it can stay. */
function destination(tab, done, status) {
  if (tab === APPLIED) {
    if (status === SKIPPED) return SKIPPED;
    return done === false || ![...SENT, ''].includes(status) ? MAIN : null;
  }
  if (done === true || SENT.includes(status)) return APPLIED;
  if (tab === SKIPPED) return [SKIPPED, ''].includes(status) ? null : MAIN;
  return status === SKIPPED ? SKIPPED : null;
}

function moveFrom(tab) {
  const book = SpreadsheetApp.getActiveSpreadsheet(), sheet = book.getSheetByName(tab);
  const rows = sheet.getDataRange().getValues(), col = columns(sheet), width = sheet.getLastColumn();
  for (let i = rows.length - 1; i > 0; i--) {              // bottom up, so the row numbers above stay right
    const row = rows[i], value = name => row[col[name] - 1];
    const to = value('Job Role') ? destination(tab, value('Done'), value('Status')) : null;
    if (!to) continue;
    const target = book.getSheetByName(to);
    target.insertRowBefore(2);
    const from = sheet.getRange(i + 1, 1, 1, width);
    from.copyTo(target.getRange(2, 1));                    // values, links, colours and the tick box
    const put = (name, v) => target.getRange(2, col[name]).setValue(v);
    put('Done', to === APPLIED);
    put('Status', to === APPLIED ? (SENT.includes(value('Status')) ? value('Status') : 'Applied') : to === SKIPPED ? SKIPPED : openStatus(value));
    if (to !== APPLIED) target.getRange(2, col['Applied Date']).clearContent();
    else if (!value('Applied Date')) {
      put('Applied Date', Utilities.formatDate(new Date(), book.getSpreadsheetTimeZone(), 'yyyy-MM-dd'));
      target.getRange(2, col['Applied Date']).setNumberFormat('yyyy-mm-dd');
    }
    SpreadsheetApp.flush();
    const copy = target.getRange(2, 1, 1, width);
    if (![from, copy].every(r => sameJob(r.getValues()[0], row, col))) {      // the app sorted the tab in this very second
      target.deleteRow(2);                                 // undo the copy, delete nothing. The row moves with the next click
      continue;
    }
    sheet.deleteRow(i + 1);
    if (to === MAIN) sortMain(target, col);
  }
}

function sameJob(a, b, col) {
  return ['Job ID', 'Job Role'].every(name => a[col[name] - 1] === b[col[name] - 1]);
}

/** The status of a job that comes back to the main tab. */
function openStatus(value) {
  if (OPEN.includes(value('Status'))) return value('Status');
  if (String(value('Gaps')).includes('CHECK:')) return 'Needs Review';
  return value('New Resume Link') ? 'Ready to Apply' : 'New';
}

/** Home country first, then best score, as after a run. */
function sortMain(sheet, col) {
  sheet.getRange(2, 1, sheet.getLastRow() - 1, sheet.getLastColumn())
    .sort([{ column: col['Region'], ascending: true }, { column: col['Match Score'], ascending: false }]);
}

/** {column name: number}, read from the header row. */
function columns(sheet) {
  const out = {};
  sheet.getRange(1, 1, 1, sheet.getLastColumn()).getValues()[0].forEach((name, i) => { out[name] = i + 1; });
  return out;
}
