// Runs app.js against a tiny fake sign-in page: a fast double submit must not leave the busy words stuck, and the
// password goes back to hidden when the form is sent. Run by tests/test_web_gaps_1203.py.
import { readFileSync } from 'node:fs';
import test from 'node:test';
import assert from 'node:assert/strict';

const SRC = readFileSync(new URL('../src/equanta/web/static/app.js', import.meta.url), 'utf8');

class El {
  constructor(name, text = '') {
    this.name = name; this.attrs = new Map(); this.on = {}; this.text = text; this.dataset = {}; this.disabled = false;
    this.type = ''; this.kids = [];
    this.classList = { add() {}, remove() {}, contains: () => false, toggle() {} };
  }
  get textContent() { return this.text; }
  set textContent(v) { this.text = v; }
  setAttribute(k, v) { this.attrs.set(k, String(v)); }
  getAttribute(k) { return this.attrs.has(k) ? this.attrs.get(k) : null; }
  removeAttribute(k) {
    this.attrs.delete(k);
    if (k.startsWith('data-')) this.dataset[k.slice(5)] = '';  // a data-* attribute and its dataset entry go together
  }
  addEventListener(type, fn) { (this.on[type] ||= []).push(fn); }
  querySelectorAll(s) {
    if (s === 'button[type="submit"]') return this.kids.filter((k) => k.name.startsWith('submit'));
    if (s === '.pw__toggle') return this.kids.filter((k) => k.name === 'pw');
    return [];
  }
}

const form = new El('form');
const signIn = new El('submit-signin', 'Sign in'), google = new El('submit-google', 'Continue with Google');
signIn.dataset.busy = 'Signing in…'; google.dataset.busy = 'Opening Google…';
const pw = new El('pw'); pw.attrs.set('aria-controls', 'si-password'); pw.attrs.set('aria-pressed', 'false');
const field = new El('field'); field.type = 'password';
form.kids = [signIn, google, pw];
const timers = [];
globalThis.setTimeout = (fn, ms = 0) => { timers.push({ fn, ms }); return timers.length; };
// like a browser: the shortest waits run first, so two zero-delay switches both run before either retry
const runTimers = () => { timers.sort((a, b) => a.ms - b.ms); while (timers.length) timers.shift().fn(); };
const pageshow = [];
globalThis.addEventListener = (t, fn) => { if (t === 'pageshow') pageshow.push(fn); };
globalThis.requestAnimationFrame = () => {};
globalThis.matchMedia = () => ({ matches: false, addEventListener() {} });
globalThis.location = { hash: '' };
globalThis.innerHeight = 800;
globalThis.document = {
  documentElement: new El('html'), activeElement: null, addEventListener() {},
  querySelector: () => null,
  getElementById: (id) => (id === 'si-password' ? field : null),
  querySelectorAll: (s) => (s === '.signin__card form:not([data-autosubmit])' ? [form] : s === '.pw__toggle' ? [pw] : []),
};
await import('data:text/javascript,' + encodeURIComponent(SRC));

const submit = (who) => (form.on.submit || []).forEach((fn) => fn({ submitter: who }));

test('a double submit keeps the real label and the pressed button shows the busy words', () => {
  submit(signIn);
  submit(signIn);  // a fast second submit, before the first one has switched the button off
  timers.sort((a, b) => a.ms - b.ms);
  timers.shift().fn(); timers.shift().fn();  // both zero-delay switches run, before either retry
  assert.ok(signIn.disabled && google.disabled);
  assert.equal(signIn.text, 'Signing in…');
  runTimers();     // the retries: buttons on again, with the real words
  assert.equal(signIn.text, 'Sign in');
  assert.equal(signIn.text, 'Sign in');
  assert.equal(google.text, 'Continue with Google');
  assert.ok(!signIn.disabled && !google.disabled);
});

test('the pressed button shows the busy words while the form is sent', () => {
  submit(google);
  // run only the busy switch (delay 0); the retry timer would undo it
  timers.sort((a, b) => a.ms - b.ms);
  timers.shift().fn();
  assert.equal(google.text, 'Opening Google…');
  assert.equal(signIn.text, 'Sign in');
  timers.length = 0;
  pageshow.forEach((fn) => fn());
});

test('the show-password button flips the field and its pressed state', () => {
  (pw.on.click || []).forEach((fn) => fn());
  assert.equal(field.type, 'text');
  assert.equal(pw.getAttribute('aria-pressed'), 'true');
});

test('sending the form hides the password again', () => {
  assert.equal(field.type, 'text');
  submit(signIn);
  assert.equal(field.type, 'password');
  assert.equal(pw.getAttribute('aria-pressed'), 'false');
});

test('the password goes back to hidden when the page is shown again from the back/forward cache', () => {
  (pw.on.click || []).forEach((fn) => fn());  // shown
  assert.equal(field.type, 'text');
  assert.equal(pw.getAttribute('aria-pressed'), 'true');
  pageshow.forEach((fn) => fn());             // the browser restores the page
  assert.equal(field.type, 'password');
  assert.equal(pw.getAttribute('aria-pressed'), 'false');
});
