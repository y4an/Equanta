// Runs a site script against a tiny fake page to check the phone menu: focus moves into the sheet on open,
// Tab and Shift+Tab stay inside it, and Esc or the button give focus back. The script is mk-site.js (public
// pages) or app.js (signed-in pages): NAV_SCRIPT names it. Run by tests/test_web_gaps_1203.py.
import { readFileSync } from 'node:fs';
import test from 'node:test';
import assert from 'node:assert/strict';

const SCRIPT = process.env.NAV_SCRIPT ?? 'mk-site.js';
const SRC = readFileSync(new URL(`../src/equanta/web/static/${SCRIPT}`, import.meta.url), 'utf8');

class El {
  constructor(name) {
    this.name = name; this.attrs = new Map(); this.on = {}; this.kids = []; this.inert = false;
    const set = new Set();
    this.classList = {
      add: (c) => set.add(c), remove: (c) => set.delete(c), contains: (c) => set.has(c),
      toggle: (c, force) => { if (force === undefined ? !set.has(c) : force) set.add(c); else set.delete(c); },
    };
  }
  setAttribute(k, v) { this.attrs.set(k, String(v)); }
  getAttribute(k) { return this.attrs.has(k) ? this.attrs.get(k) : null; }
  removeAttribute(k) { this.attrs.delete(k); }
  addEventListener(type, fn) { (this.on[type] ||= []).push(fn); }
  closest() { return this.name.startsWith('link') ? this : null; }
  querySelectorAll() { return this.kids; }
  focus() { doc.activeElement = this; }
}

const toggle = new El('toggle'), menu = new El('menu');
const links = [new El('link1'), new El('link2'), new El('link3')];
menu.kids = links;
const main = new El('main'), footer = new El('footer');
const cta = new El('cta');  // a visible bar control that sits in the page between the links and the close button
const doc = {
  activeElement: null, on: {},
  documentElement: new El('html'),
  querySelector: (s) => (s === '.nav__toggle' ? toggle : s === '.nav__links' ? menu : null),
  getElementById: (id) => (id === 'menu' ? menu : null),
  querySelectorAll: (s) => (s === 'main, footer' ? [main, footer] : []),
  addEventListener(type, fn) { (this.on[type] ||= []).push(fn); },
};
globalThis.document = doc;
globalThis.location = { hash: '' };
globalThis.innerHeight = 800;
globalThis.matchMedia = () => ({ matches: false, addEventListener() {} });
globalThis.addEventListener = () => {};
globalThis.requestAnimationFrame = () => {};
await import('data:text/javascript,' + encodeURIComponent(SRC));

const key = (k, extra = {}) => {
  const ev = { key: k, shiftKey: false, prevented: false, preventDefault() { this.prevented = true; }, ...extra };
  for (const fn of doc.on.keydown || []) fn(ev);
  return ev;
};
const click = (el) => (el.on.click || []).forEach((fn) => fn({ target: el }));
const isOpen = () => menu.classList.contains('is-open');

test('opening moves focus into the sheet and shuts the page behind it', () => {
  click(toggle);
  assert.ok(isOpen());
  assert.equal(toggle.getAttribute('aria-expanded'), 'true');
  assert.equal(doc.activeElement, links[0]);
  assert.ok(main.inert && footer.inert);
});

test('Tab from the last control wraps to the first, Shift+Tab from the first wraps to the last', () => {
  toggle.focus();  // the close button is part of the trap, after the links
  assert.ok(key('Tab').prevented && doc.activeElement === links[0]);
  assert.ok(key('Tab', { shiftKey: true }).prevented && doc.activeElement === toggle);
});

// The bar's own controls (the sign-up button, the account button) sit in the page between the links and the
// close button and are visible on a phone. A real browser would Tab into them, so the trap steers every Tab.
test('Tab moves one step through the sheet and never reaches a bar control outside it', () => {
  links[1].focus();
  assert.ok(key('Tab').prevented && doc.activeElement === links[2]);
  assert.ok(key('Tab').prevented && doc.activeElement === toggle);  // from the last link, not the sign-up button
  assert.notEqual(doc.activeElement, cta);
  assert.ok(key('Tab', { shiftKey: true }).prevented && doc.activeElement === links[2]);
  assert.ok(key('Tab', { shiftKey: true }).prevented && doc.activeElement === links[1]);
});

test('Shift+Tab from the close button goes back to the last link', () => {
  toggle.focus();
  assert.ok(key('Tab', { shiftKey: true }).prevented && doc.activeElement === links[2]);
});

test('focus that has left the sheet is pulled back in', () => {
  const outside = new El('outside');
  outside.focus();
  assert.ok(key('Tab').prevented && doc.activeElement === links[0]);
});

test('Esc closes, returns focus to the button and frees the page', () => {
  links[1].focus();
  key('Escape');
  assert.equal(isOpen(), false);
  assert.equal(doc.activeElement, toggle);
  assert.equal(toggle.getAttribute('aria-expanded'), 'false');
  assert.ok(!main.inert && !footer.inert);
});

test('Esc and Tab do nothing while the sheet is closed', () => {
  const was = doc.activeElement;
  assert.equal(key('Tab').prevented, false);
  key('Escape');
  assert.equal(doc.activeElement, was);
});

test('the button closes it again and keeps focus on itself', () => {
  click(toggle);
  assert.ok(isOpen());
  toggle.focus();
  click(toggle);
  assert.equal(isOpen(), false);
  assert.equal(doc.activeElement, toggle);
});

test('a tap on a link closes the sheet without taking focus from where the link goes', () => {
  click(toggle);
  links[2].focus();
  (menu.on.click || []).forEach((fn) => fn({ target: links[2] }));  // the click bubbles up to the menu
  assert.equal(isOpen(), false);
});
