// Runs app.js against a tiny fake locked sign-in page with a fake clock. Run by tests/test_web_lockout_countdown.py.
import { readFileSync } from 'node:fs';
import test from 'node:test';
import assert from 'node:assert/strict';

const SRC = readFileSync(new URL('../src/equanta/web/static/app.js', import.meta.url), 'utf8');

class El {
  constructor(name, text = '') {
    this.name = name; this.attrs = new Map(); this.on = {}; this.text = text; this.dataset = {}; this.disabled = false;
    this.kids = []; this.className = '';
    this.classList = { add() {}, remove() {}, contains: () => false, toggle() {} };
  }
  get textContent() { return this.text; }
  set textContent(v) { this.text = v; if (v === '') this.kids = []; }
  setAttribute(k, v) { this.attrs.set(k, String(v)); }
  getAttribute(k) { return this.attrs.has(k) ? this.attrs.get(k) : null; }
  removeAttribute(k) { this.attrs.delete(k); }
  addEventListener(type, fn) { (this.on[type] ||= []).push(fn); }
  append(...k) { this.kids.push(...k); }
  querySelectorAll() { return []; }
}

// a fake clock and interval, so a test can move time by hand
let now = 1_000_000;
Date.now = () => now;
const intervals = new Map();
let nextId = 1;
globalThis.setInterval = (fn) => { intervals.set(nextId, fn); return nextId++; };
globalThis.clearInterval = (id) => { intervals.delete(id); };
globalThis.setTimeout = () => 1;
globalThis.addEventListener = () => {};
globalThis.requestAnimationFrame = () => {};
globalThis.matchMedia = () => ({ matches: false, addEventListener() {} });
globalThis.location = { hash: '' };
globalThis.innerHeight = 800;
const advance = (s) => { now += s * 1000; [...intervals.values()].forEach((fn) => fn()); };

const box = new El('box', 'Too many tries. Wait 2 minutes and try again.');
box.setAttribute('data-retry-in', '83');
const signIn = new El('submit-signin', 'Sign in');
signIn.disabled = true; signIn.setAttribute('data-locked', '1');
const form = new El('form');
const spans = [];
globalThis.document = {
  documentElement: new El('html'), activeElement: null, addEventListener() {},
  createElement: (t) => { const s = new El(t); spans.push(s); return s; },
  querySelector: () => null,
  getElementById: () => null,
  querySelectorAll: (s) => (s === '[data-retry-in]' ? [box] : s === 'button[data-locked]' ? [signIn] : []),
};
await import('data:text/javascript,' + encodeURIComponent(SRC));
const [seen, heard] = spans;

test('the page starts with the time left on screen and the button off', () => {
  assert.equal(seen.text, 'Too many tries. Try again in 1:23');
  assert.equal(seen.getAttribute('aria-hidden'), 'true');
  assert.ok(signIn.disabled);
  assert.deepEqual(box.kids, [seen, heard]);
});

test('the screen-reader copy is read as a rounded-up time, not every second', () => {
  assert.equal(heard.text, 'Too many tries. Try again in 1 minute 30 seconds.');
  const said = [];
  for (let i = 0; i < 30; i++) {
    advance(1);
    if (!said.length || said[said.length - 1] !== heard.text) said.push(heard.text);
  }
  // 30 seconds of ticks change the spoken text only at the 15-second steps (90 -> 75 -> 60)
  assert.equal(said.length, 3);
  assert.equal(said.at(-1), 'Too many tries. Try again in 1 minute.');
});

test('the screen text counts down every second', () => {
  assert.equal(seen.text, 'Too many tries. Try again in 0:53');
  advance(1);
  assert.equal(seen.text, 'Too many tries. Try again in 0:52');
  advance(1);
  assert.equal(seen.text, 'Too many tries. Try again in 0:51');
});

test('at zero the button comes on and both copies say so', () => {
  assert.ok(signIn.disabled);
  advance(60);
  assert.equal(seen.text, 'You can try again now.');
  assert.equal(heard.text, 'You can try again now.');
  assert.ok(!signIn.disabled);
  assert.equal(signIn.getAttribute('data-locked'), null);
  assert.equal(intervals.size, 0);  // the timer stops
});
