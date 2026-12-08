// Runs app.js against a tiny fake page with due tags and the Next up panel, on a fixed local day.
// Run by tests/test_pipeline_pages.py.
import { readFileSync } from 'node:fs';
import test from 'node:test';
import assert from 'node:assert/strict';

const SRC = readFileSync(new URL('../src/equanta/web/static/app.js', import.meta.url), 'utf8');

// the visitor's local day is 12 Dec 2026, 23:59: a server on UTC would already say the 13th
const RealDate = Date;
globalThis.Date = class extends RealDate {
  constructor(...a) { if (a.length) super(...a); else super(2026, 11, 12, 23, 59); }
};

class El {
  constructor(dataset = {}, text = '') {
    this.dataset = dataset; this.textContent = text; this.title = ''; this.hidden = false; this.kids = {};
    this.classes = new Set(); this.attrs = new Map();
    this.classList = { add: (c) => this.classes.add(c), remove() {}, contains: (c) => this.classes.has(c), toggle() {} };
  }
  setAttribute(k, v) { this.attrs.set(k, String(v)); }
  getAttribute(k) { return this.attrs.has(k) ? this.attrs.get(k) : null; }
  addEventListener() {}
  querySelector(s) { return this.kids[s] || null; }
  querySelectorAll(s) { return this.kids[s] || []; }
}

const tag = (due, text) => new El({ due, was: text.replace('Due ', '') }, text);
const tags = [tag('2026-12-11', 'Due 11 Dec'), tag('2026-12-12', 'Due 12 Dec'), tag('2026-12-13', 'Due 13 Dec')];
const lis = ['2026-12-11', '2026-12-19', '2026-12-20'].map((day) => new El({ day }));
const list = new El(); list.kids['li[data-day]'] = lis;
const none = new El();
const box = new El({ soonDays: '7' });
box.kids['[data-nextup-list]'] = list; box.kids['[data-nextup-empty]'] = none;
none.hidden = true;
// a second panel whose only item is past the window: its list goes and the empty state shows
const far = [new El({ day: '2026-12-25' })];
const list2 = new El(); list2.kids['li[data-day]'] = far;
const none2 = new El(); none2.hidden = true;
const box2 = new El({ soonDays: '7' });
box2.kids['[data-nextup-list]'] = list2; box2.kids['[data-nextup-empty]'] = none2;

globalThis.document = {
  documentElement: new El(), activeElement: null, addEventListener() {},
  createElement: () => new El(), querySelector: () => null, getElementById: () => null,
  querySelectorAll: (s) => (s === '[data-due]' ? tags : s === '[data-nextup]' ? [box, box2] : []),
};
globalThis.addEventListener = () => {};
globalThis.requestAnimationFrame = () => {};
globalThis.setTimeout = () => 1;
globalThis.setInterval = () => 1;
globalThis.matchMedia = () => ({ matches: false, addEventListener() {} });
globalThis.location = { hash: '' };
globalThis.innerHeight = 800;
await import('data:text/javascript,' + encodeURIComponent(SRC));

test('a date before the visitor\'s own today is Overdue, today is Due today, later keeps its date', () => {
  assert.equal(tags[0].textContent, 'Overdue');
  assert.equal(tags[0].title, 'Was due 11 Dec');
  assert.ok(tags[0].classes.has('is-overdue'));
  assert.equal(tags[1].textContent, 'Due today');
  assert.ok(!tags[1].classes.has('is-overdue'));
  assert.equal(tags[2].textContent, 'Due 13 Dec');
});

test('Next up hides what is past the window by the visitor\'s own date and keeps the rest', () => {
  assert.deepEqual(lis.map((li) => li.hidden), [false, false, true]); // the 19th is +7; the 20th is +8
  assert.equal(list.hidden, false);
  assert.equal(none.hidden, true);
});

test('when every item is past the window the list is hidden and the empty state shows', () => {
  assert.equal(far[0].hidden, true);
  assert.equal(list2.hidden, true);
  assert.equal(none2.hidden, false);
});
