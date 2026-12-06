// Equanta, the signed-out pages: the menu, the hero's entrance, the number line landing in turn,
// and the early-access form's checks. Everything here only adds to a page that already works
// without it: the forms post normally and every section shows its finished state.

const html = document.documentElement;
const reduced = () => matchMedia('(prefers-reduced-motion: reduce)').matches;

// ---- the menu (under 1024px): one button opens the full sheet, any tap on a link closes it
const toggle = document.querySelector('.nav__toggle');
const menu = document.getElementById('menu');
if (toggle && menu) {
  // while the sheet is open: focus goes into it, Tab stays among its links and the close button (the button
  // is last), and the page behind is inert. Closing with Esc or the button puts focus back on the button.
  const FOCUSABLE = 'a[href], button:not([disabled]), input:not([disabled]), select, textarea, [tabindex]:not([tabindex="-1"])';
  const behind = [...document.querySelectorAll('main, footer')];
  // only links that are drawn: one that is display:none (the sheet's sign-up button from 640px) cannot take focus
  const items = () => [...[...menu.querySelectorAll(FOCUSABLE)].filter((el) => el.getClientRects().length), toggle];
  const isOpen = () => menu.classList.contains('is-open');
  const set = (open, giveBack = false) => {
    toggle.setAttribute('aria-expanded', String(open));
    menu.classList.toggle('is-open', open);
    for (const el of behind) el.inert = open;
    if (open) {
      items()[0].focus();
      // if the browser has not yet made the sheet visible, try once more on the next frame
      if (document.activeElement !== items()[0] && typeof requestAnimationFrame === 'function') requestAnimationFrame(() => items()[0].focus());
    }
    else if (giveBack) toggle.focus();
  };
  toggle.addEventListener('click', () => set(toggle.getAttribute('aria-expanded') !== 'true', true));
  menu.addEventListener('click', (ev) => { if (ev.target.closest('a')) set(false); });
  document.addEventListener('keydown', (ev) => {
    if (!isOpen()) return;
    if (ev.key === 'Escape') { set(false, true); return; }
    if (ev.key !== 'Tab') return;
    // every Tab is steered here: the bar's other controls (sign-up button, account button) sit between the
    // links and the close button in the page, so the browser's own next step would leave the sheet
    const all = items(), at = all.indexOf(document.activeElement);
    const next = at === -1 ? (ev.shiftKey ? all.length - 1 : 0) : (at + (ev.shiftKey ? -1 : 1) + all.length) % all.length;
    ev.preventDefault();
    all[next].focus();
  });
  matchMedia('(min-width: 1024px)').addEventListener('change', () => set(false));
}

// ---- the nav's button: on the close's screen it focuses the close form, else the hero's
for (const a of document.querySelectorAll('[data-access-link]')) {
  a.addEventListener('click', (ev) => {
    const close = document.getElementById('email-close');
    const hero = document.getElementById('email-hero');
    const foot = document.querySelector('footer.closing');
    const target = close && foot && foot.getBoundingClientRect().top < innerHeight * 0.5 ? close : hero;
    if (!target) return;
    ev.preventDefault();
    target.focus({ preventScroll: true });
    target.scrollIntoView({ block: 'center', behavior: 'auto' });
  });
}

// ---- the hero's entrance: the h1 rises line by line out of word masks, then the rest fades up
function enter() {
  const hero = document.querySelector('.hero[data-enter]');
  if (!hero) return;
  const h1 = hero.querySelector('h1');
  const done = () => hero.classList.add('is-entered');
  if (!html.classList.contains('m-enter') || reduced() || !h1) return done();
  if (html.classList.contains('m-enter-done')) return done();   // too late: CSS has already shown it
  // coming back from the early-access form: no entrance, so the words don't slide 12px after the page has
  // scrolled the thank-you to just below the bar
  if (location.hash.startsWith('#access-')) return done();
  const original = h1.innerHTML;
  const text = h1.textContent;
  const words = text.trim().split(/\s+/);
  h1.setAttribute('aria-label', text.trim());
  h1.textContent = '';
  const spans = words.map((w, i) => {
    const outer = document.createElement('span');
    outer.className = 'm-w';
    outer.setAttribute('aria-hidden', 'true');
    const inner = document.createElement('span');
    inner.className = 'm-w__in';
    inner.textContent = w;
    outer.append(inner);
    h1.append(outer);
    if (i < words.length - 1) h1.append(' ');
    return outer;
  });
  // one line index per word, from where the browser broke the lines
  let line = -1, top = null;
  for (const s of spans) {
    if (top === null || Math.abs(s.offsetTop - top) > 2) { line += 1; top = s.offsetTop; }
    s.firstChild.style.setProperty('--l', String(line));
  }
  [...hero.querySelectorAll('.hero__c > :not(h1)')].forEach((el, k) => el.style.setProperty('--k', String(k)));
  hero.classList.add('is-entering');
  setTimeout(() => {
    hero.classList.remove('is-entering');
    h1.innerHTML = original;    // give the h1 its own markup back
    h1.removeAttribute('aria-label');
    done();
  }, 1300);
}
try { enter(); } catch (err) { document.querySelector('.hero[data-enter]')?.classList.add('is-entered'); }

// ---- the loan check's number line: its rows land in turn when it comes on screen. The hidden start (nl-ready)
// is set only here, so without script, with reduced motion, or if this fails, every row simply shows.
const numline = document.querySelector('[data-numline]');
if (numline && 'IntersectionObserver' in window && !reduced()) {
  const rows = [...numline.children];
  html.classList.add('nl-ready');
  const seen = new IntersectionObserver((hits) => {
    if (!hits.some((h) => h.isIntersecting)) return;
    for (const row of rows) row.classList.add('is-in');
    seen.disconnect();
  }, { threshold: 0.3 });
  seen.observe(numline);
}

// ---- the early-access forms: checked on submit, the reason under the field
const EMPTY = 'Type your email address to request early access.';
const NOT_EMAIL = 'That email address is missing an @ or the part after it.';
const NO_SPACES = 'Enter an email address without spaces.';
const looksLikeEmail = (v) => /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(v);
for (const form of document.querySelectorAll('form[data-access]')) {
  const input = form.querySelector('input[name="email"]');
  const out = form.querySelector('[data-field-error]');
  if (!input || !out) continue;
  form.addEventListener('submit', (ev) => {
    const v = input.value.trim();
    const why = !v ? EMPTY : /\s/.test(v) ? NO_SPACES : !looksLikeEmail(v) ? NOT_EMAIL : '';
    if (!why) { input.removeAttribute('aria-invalid'); out.textContent = ''; return; }
    ev.preventDefault();
    input.setAttribute('aria-invalid', 'true');
    out.textContent = why;
    input.focus();
  });
}

// ---- coming back from the early-access form: land on that form's confirmation (and say it to a screen reader),
// or, after a refusal, on the field that has the reason under it
const landed = location.hash.startsWith('#access-') ? document.getElementById(location.hash.slice(1)) : null;
if (landed && landed.classList.contains('access--done')) {
  landed.setAttribute('tabindex', '-1');
  landed.focus({ preventScroll: true });
  landed.scrollIntoView({ block: 'center', behavior: 'auto' });
}
const refused = document.querySelector('form[data-access] input[aria-invalid="true"]');
if (refused) {
  refused.focus({ preventScroll: true });
  refused.scrollIntoView({ block: 'center', behavior: 'auto' });
}
