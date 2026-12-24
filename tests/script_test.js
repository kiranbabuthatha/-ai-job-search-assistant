// A small stand-in for Google's spreadsheet objects, to run google_script/Code.gs outside Google.
const fs = require('fs'), vm = require('vm'), assert = require('assert');
const COLUMNS = JSON.parse(fs.readFileSync(0, 'utf8')), at = name => COLUMNS.indexOf(name);

class Range {
  constructor(sheet, r, c, h = 1, w = 1) { Object.assign(this, { sheet, r, c, h, w }); }
  getSheet() { return this.sheet; }
  getColumn() { return this.c; }
  getLastColumn() { return this.c + this.w - 1; }
  getValues() { return Array.from({ length: this.h }, (_, i) => Array.from({ length: this.w }, (_, j) => (this.sheet.rows[this.r - 1 + i] || [])[this.c - 1 + j] ?? '')); }
  setValue(v) { this.sheet.rows[this.r - 1][this.c - 1] = v; return this; }
  clearContent() { return this.setValue(''); }
  setNumberFormat() { return this; }
  copyTo(to) { this.getValues()[0].forEach((v, j) => { to.sheet.rows[to.r - 1][to.c - 1 + j] = v; }); }
  sort(keys) {
    const part = this.sheet.rows.splice(this.r - 1, this.h);
    part.sort((a, b) => { for (const k of keys) { const [x, y] = [a[k.column - 1], b[k.column - 1]]; if (x !== y) return (x < y ? -1 : 1) * (k.ascending ? 1 : -1); } return 0; });
    this.sheet.rows.splice(this.r - 1, 0, ...part);
  }
}
class Sheet {
  constructor(name) { this.name = name; this.rows = [[...COLUMNS]]; }
  getName() { return this.name; }
  getLastColumn() { return COLUMNS.length; }
  getLastRow() { return this.rows.length; }
  getDataRange() { return new Range(this, 1, 1, this.rows.length, COLUMNS.length); }
  getRange(...a) { return new Range(this, ...a); }
  insertRowBefore(n) { this.rows.splice(n - 1, 0, COLUMNS.map(() => '')); }
  deleteRow(n) { this.rows.splice(n - 1, 1); }
}
const tabs = Object.fromEntries(['Sheet1', 'Applied', 'Skipped', 'Add Links'].map(n => [n, new Sheet(n)]));
const box = {
  SpreadsheetApp: { getActiveSpreadsheet: () => ({ getSheetByName: n => tabs[n], getSpreadsheetTimeZone: () => 'Europe/Berlin' }), flush() { box.onFlush(); } },
  LockService: { getDocumentLock: () => ({ waitLock() {}, releaseLock() {} }) }, Utilities: { formatDate: () => '2026-12-24' }, onFlush() {},
};
vm.createContext(box);
vm.runInContext(fs.readFileSync(process.argv[2], 'utf8') + ';this.api = { onEdit, moveJobs, destination };', box);

const job = (id, extra = {}) => COLUMNS.map(c => ({ Done: false, 'Job Role': 'Role ' + id, 'Job ID': id, Status: 'New', 'Match Score': 80, Region: '2 Germany', ...extra })[c] ?? '');
const ids = tab => tabs[tab].rows.slice(1).map(r => r[at('Job ID')]).join('');
const cell = (tab, row, name) => tabs[tab].rows[row - 1][at(name)];
const click = (tab, row, name, v) => { tabs[tab].rows[row - 1][at(name)] = v; box.api.onEdit({ range: new Range(tabs[tab], row, at(name) + 1) }); };

tabs.Sheet1.rows.push(job('a', { 'Match Score': 90, Notes: 'mine' }), job('b', { 'New Resume Link': 'CV' }), job('c'), job('d'));
click('Sheet1', 2, 'Notes', 'still mine');                               // other columns do nothing
assert.equal(ids('Sheet1'), 'abcd');
click('Sheet1', 2, 'Done', true);
assert.deepEqual([ids('Sheet1'), ids('Applied'), cell('Applied', 2, 'Status'), cell('Applied', 2, 'Applied Date'), cell('Applied', 2, 'Notes')], ['bcd', 'a', 'Applied', '2026-12-24', 'still mine']);
click('Sheet1', 2, 'Status', 'Applied');                                 // choosing the status works like the tick box
assert.deepEqual([ids('Sheet1'), ids('Applied'), cell('Applied', 2, 'Done')], ['cd', 'ba', true]);
click('Sheet1', 3, 'Status', 'Skipped');
assert.deepEqual([ids('Sheet1'), ids('Skipped')], ['c', 'd']);
click('Applied', 3, 'Status', 'Interview');                              // stays in Applied
assert.equal(ids('Applied'), 'ba');
click('Applied', 2, 'Done', false);                                      // a wrong tick: back to the list, sorted
assert.deepEqual([ids('Sheet1').split('').sort().join(''), ids('Applied'), cell('Sheet1', ids('Sheet1').indexOf('b') + 2, 'Status')], ['bc', 'a', 'Ready to Apply']);
click('Applied', 2, 'Done', false);
assert.deepEqual([ids('Sheet1')[0], cell('Sheet1', 2, 'Status'), cell('Sheet1', 2, 'Applied Date')], ['a', 'New', '']);
click('Skipped', 2, 'Status', 'New');
assert.deepEqual([ids('Sheet1').length, ids('Skipped')], [4, '']);
tabs.Sheet1.rows.slice(1, 4).forEach(r => { r[at('Done')] = true; });    // the menu entry moves several at once
box.api.moveJobs();
assert.deepEqual([ids('Sheet1').length, ids('Applied').length], [1, 3]);

tabs.Sheet1.rows = [[...COLUMNS], job('x', { Done: true }), job('y')]; tabs.Applied.rows = [[...COLUMNS]];
let once = true;
box.onFlush = () => { if (once) { once = false; tabs.Sheet1.rows.splice(1, 2, tabs.Sheet1.rows[2], tabs.Sheet1.rows[1]); } };
box.api.moveJobs();                                                      // the tab was sorted in the middle of a move: nothing is lost
assert.deepEqual([ids('Sheet1'), ids('Applied')], ['yx', '']);
box.api.moveJobs();
assert.deepEqual([ids('Sheet1'), ids('Applied')], ['y', 'x']);

const table = [];
for (const tab of ['Sheet1', 'Applied', 'Skipped']) for (const done of [true, false, '']) for (const s of ['New', 'Ready to Apply', 'Needs Review', 'Applied', 'Interview', 'Rejected', 'Skipped', ''])
  table.push([tab, done, s, box.api.destination(tab, done, s)]);
console.log(JSON.stringify(table));
