/* Equanta, Signal bold. Plain JS, no libraries, no network.
   Parts: nav sheet, hero entrance, pinned chapters, letters moment,
   the 0-100 scale, filters and sort, details, confirm steps, notices and toast, copy button.
   Page data is only read from attributes and shown with textContent.
   Everything rests under prefers-reduced-motion and the pages work without it. */
(() => {
  const $ = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => [...r.querySelectorAll(s)];
  const root = document.documentElement;
  const reduce = matchMedia('(prefers-reduced-motion: reduce)');
  const clamp = (v, a = 0, b = 1) => Math.min(b, Math.max(a, v));
  root.classList.add('js');
  root.classList.remove('no-js');

  /* ---- nav sheet (phone) ---- */
  const tog = $('.nav__toggle'), links = $('.nav__links');
  if (tog && links) {
    const set = (open) => { tog.setAttribute('aria-expanded', String(open)); links.classList.toggle('is-open', open); };
    tog.addEventListener('click', () => set(tog.getAttribute('aria-expanded') !== 'true'));
    links.addEventListener('click', (e) => { if (e.target.closest('a')) set(false); });
    document.addEventListener('keydown', (e) => { if (e.key === 'Escape') set(false); });
  }

  /* ---- hero entrance: words rise out of masks, then the rest fades up ---- */
  const splitWords = (el) => {
    let k = 0;
    const walk = (node) => {
      [...node.childNodes].forEach((n) => {
        if (n.nodeType === 3) {
          const frag = document.createDocumentFragment();
          n.textContent.split(/(\s+)/).forEach((t) => {
            if (!t) return;
            if (/^\s+$/.test(t)) { frag.append(' '); return; }
            const w = document.createElement('span'); w.className = 'w';
            const i = document.createElement('span'); i.textContent = t; i.style.setProperty('--k', Math.min(k++, 8));
            w.append(i); frag.append(w);
          });
          n.replaceWith(frag);
        } else if (n.nodeType === 1) walk(n);
      });
    };
    walk(el);
  };
  const enter = $$('[data-enter]');
  if (enter.length && !reduce.matches && root.classList.contains('enter')) {
    enter.forEach((h) => $$('[data-split]', h).forEach(splitWords));
    $$('[data-enter] .fade').forEach((f, i) => f.style.setProperty('--f', i));
    requestAnimationFrame(() => requestAnimationFrame(() => root.classList.add('go')));
  } else root.classList.add('go');

  /* ---- scroll helper: one passive listener, one rAF ---- */
  const onScroll = (fn) => {
    let t = false;
    const run = () => { t = false; fn(); };
    const kick = () => { if (!t) { t = true; requestAnimationFrame(run); } };
    addEventListener('scroll', kick, { passive: true });
    addEventListener('resize', kick);
    fn();
  };

  /* ---- moment 1: pinned chapters (live on a wide, tall screen; otherwise stacked) ---- */
  const pin = $('[data-pin]');
  if (pin) {
    const steps = $$('.step', pin), panels = $$('.pin__frame .panel', pin), dots = $$('.pin__prog i', pin);
    const canLive = () => !reduce.matches && innerWidth >= 1024 && innerHeight >= 640;
    let idx = -1;
    const show = (i) => {
      if (i === idx) return; idx = i;
      steps.forEach((s, j) => s.classList.toggle('is-on', j === i));
      panels.forEach((p, j) => p.classList.toggle('is-on', j === i));
      dots.forEach((d, j) => d.classList.toggle('is-on', j <= i));
    };
    onScroll(() => {
      const live = canLive();
      pin.classList.toggle('pin-live', live);
      if (!live) { steps.forEach((s) => s.classList.remove('is-on')); panels.forEach((p) => p.classList.remove('is-on')); idx = -1; return; }
      const r = pin.getBoundingClientRect();
      const total = pin.offsetHeight - innerHeight;
      const p = clamp(-r.top / Math.max(1, total));
      show(Math.min(steps.length - 1, Math.floor(p * steps.length * 0.999)));
    });
  }

  /* ---- moment 2: letters assemble (scrubbed to scroll; still on a phone and under reduced motion) ---- */
  const st = $('[data-letters]');
  if (st && !reduce.matches && innerWidth >= 640) {
    const text = st.textContent.trim();
    st.setAttribute('aria-label', text);
    st.textContent = '';
    let a = 0x9e3779b1;
    const rnd = () => { a = (a + 0x6D2B79F5) | 0; let t = Math.imul(a ^ (a >>> 15), 1 | a); t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t; return ((t ^ (t >>> 14)) >>> 0) / 4294967296; };
    const chars = [];
    const hlFrom = st.dataset.hl || '';
    text.split(' ').forEach((word, wi, arr) => {
      const lw = document.createElement('span'); lw.className = 'lw'; lw.setAttribute('aria-hidden', 'true');
      [...word].forEach((c) => {
        const s = document.createElement('span'); s.className = 'ch'; s.textContent = c;
        s.style.setProperty('--dx', ((rnd() * 2 - 1) * 1.4).toFixed(2));
        s.style.setProperty('--dy', ((0.5 + rnd() * 1.2) * (rnd() < .55 ? 1 : -1)).toFixed(2));
        s.style.setProperty('--rt', ((rnd() * 2 - 1) * 40).toFixed(1));
        if (hlFrom && word.replace(/[.,]/g, '') === hlFrom) s.classList.add('hl');
        lw.append(s); chars.push(s);
      });
      st.append(lw);
      if (wi < arr.length - 1) st.append(' ');
    });
    onScroll(() => {
      const r = st.getBoundingClientRect(), vh = innerHeight;
      const t = clamp((vh * 1.0 - r.top) / (vh * 0.55));
      chars.forEach((c, i) => {
        const e = clamp((t - (i / chars.length) * 0.5 * 0.6) / 0.4);
        c.style.setProperty('--p', (1 - Math.pow(1 - e, 4)).toFixed(3));
      });
    });
  }

  /* ---- Portfolio: the 0-100 scale, filters, sort ---- */
  const scale = $('[data-scale]');
  if (scale) {
    const track = $('.scale__track', scale);
    const markers = $$('.marker', scale);
    const rows = $$('.row');
    const list = $('.rows__list');
    const readout = $('.readout');
    const two = scale.dataset.two === 'yes';
    const state = { mode: two ? 'full' : 'paper', verdict: 'all', status: 'all', industry: 'all', sort: 'rank' };
    const byId = (id) => rows.find((r) => r.dataset.id === id);
    const mk = (id) => markers.find((m) => m.dataset.id === id);
    const num = (r, k) => { const v = parseFloat(r.dataset[k]); return isNaN(v) ? null : v; };

    const visible = (r) => {
      const v = state.verdict;
      if (v === 'data') { if (r.dataset.clean !== 'no') return false; }
      else if (v !== 'all' && r.dataset.verdict !== v) return false;
      if (state.status !== 'all' && r.dataset.status !== state.status) return false;
      if (state.industry !== 'all' && r.dataset.industry !== state.industry) return false;
      return true;
    };

    const layout = () => {
      const tw = track.getBoundingClientRect().width;
      scale.style.setProperty('--tw', tw + 'px');
      const mw = parseFloat(getComputedStyle(scale).getPropertyValue('--mw')) || 40;
      const lanes = [];
      let used = 0;
      const items = markers.map((m, i) => {
        const r = byId(m.dataset.id);
        const v = r ? num(r, state.mode) : null;
        const show = v !== null;
        return { m, r, v, show, vis: show && visible(r), i };
      });
      items.filter((o) => o.show).sort((p, q) => p.v - q.v).forEach((o) => {
        const x = (tw * o.v) / 100;
        let l = 0;
        while (lanes[l] !== undefined && x - lanes[l] < mw + 6) l++;
        lanes[l] = x; o.lane = l; used = Math.max(used, l + 1);
      });
      scale.style.setProperty('--lanes', Math.max(1, used));
      items.forEach((o) => {
        const { m, r } = o;
        if (!r) return;
        m.classList.toggle('is-off', !o.show);
        m.classList.toggle('is-dim', o.show && !o.vis);
        // dashed: the listing needs better data, so its score may still move
        m.classList.toggle('is-paper', r.dataset.clean === 'no');
        m.classList.toggle('is-cap', r.dataset[state.mode === 'full' ? 'capfull' : 'cappaper'] === 'yes');
        m.classList.toggle('is-top', r.dataset.rank === '1');
        m.style.setProperty('--i', o.i);
        m.style.setProperty('--x', o.show ? o.v : 0);
        m.style.setProperty('--lane', o.lane || 0);
        m.tabIndex = o.show && o.vis ? 0 : -1;
      });
    };

    const say = (id) => {
      const first = rows.find((x) => !x.hidden);
      const r = byId(id) || first;
      if (!r || !readout) return;
      readout.replaceChildren();
      const add = (t, tag, cls) => { const s = document.createElement(tag || 'span'); s.textContent = t; if (cls) s.className = cls; readout.append(s); };
      add(r.dataset.rank + '. ' + r.dataset.name, 'b');
      if (two) add('Full picture ' + r.dataset.full + (r.dataset.capfull === 'yes' ? '*' : ''), 'span', 'num');
      add('On paper ' + r.dataset.paper + (r.dataset.cappaper === 'yes' ? '*' : ''), 'span', 'num');
      add(r.dataset.vlabel);
    };

    const byRank = (a, b) => num(a, 'rank') - num(b, 'rank');
    const dscrKey = (r) => (r.dataset.dscr === 'nodebt' ? Infinity : (num(r, 'dscr') ?? -Infinity));
    const cmps = {
      rank: byRank,
      full: (a, b) => (num(b, 'full') ?? -1) - (num(a, 'full') ?? -1) || byRank(a, b),
      paper: (a, b) => num(b, 'paper') - num(a, 'paper') || byRank(a, b),
      multiple: (a, b) => (num(a, 'multiple') ?? Infinity) - (num(b, 'multiple') ?? Infinity) || byRank(a, b),
      dscr: (a, b) => (dscrKey(a) === dscrKey(b) ? 0 : dscrKey(b) > dscrKey(a) ? 1 : -1) || byRank(a, b),
      flags: (a, b) => num(a, 'flags') - num(b, 'flags') || byRank(a, b),
    };

    const apply = () => {
      let shown = 0;
      rows.forEach((r) => { const v = visible(r); r.hidden = !v; if (v) shown++; });
      const c = $('.count'); if (c) c.textContent = 'Showing ' + shown + ' of ' + rows.length;
      const e = $('.empty'); if (e) e.hidden = shown !== 0;
      [...rows].sort(cmps[state.sort] || cmps.rank).forEach((r) => list.append(r));
      const div = $('.rows__divider');
      if (div) {
        div.hidden = state.sort !== 'rank';
        if (state.sort === 'rank') {
          const firstWarn = [...list.children].find((x) => x.dataset && x.dataset.clean === 'no' && !x.hidden);
          if (firstWarn) list.insertBefore(div, firstWarn); else list.append(div);
        }
      }
      layout();
    };

    // controls
    $$('[data-mode]', scale).forEach((b) => b.addEventListener('click', () => {
      state.mode = b.dataset.mode;
      $$('[data-mode]', scale).forEach((x) => x.setAttribute('aria-pressed', String(x === b)));
      layout();
    }));
    $$('.fchip').forEach((b) => b.addEventListener('click', () => {
      state.verdict = b.dataset.v;
      $$('.fchip').forEach((x) => x.setAttribute('aria-pressed', String(x === b)));
      apply();
    }));
    const sel = (id, key) => { const el = $(id); if (el) el.addEventListener('change', (e) => { state[key] = e.target.value; apply(); }); };
    sel('#f-status', 'status'); sel('#f-industry', 'industry'); sel('#f-sort', 'sort');

    // linked hover: marker <-> row
    const hot = (id, on) => { const r = byId(id), m = mk(id); if (r) r.classList.toggle('is-hot', on); if (m) m.classList.toggle('is-hot', on); if (on) say(id); };
    markers.forEach((m) => { m.addEventListener('mouseenter', () => hot(m.dataset.id, true)); m.addEventListener('mouseleave', () => hot(m.dataset.id, false)); m.addEventListener('focus', () => hot(m.dataset.id, true)); m.addEventListener('blur', () => hot(m.dataset.id, false)); });
    rows.forEach((r) => { r.addEventListener('mouseenter', () => hot(r.dataset.id, true)); r.addEventListener('mouseleave', () => hot(r.dataset.id, false)); r.addEventListener('focus', () => hot(r.dataset.id, true)); r.addEventListener('blur', () => hot(r.dataset.id, false)); });

    // entrance: markers drop onto the scale one by one (the page's signature)
    if (!reduce.matches) scale.classList.add('pre', 'drop');
    apply(); say();
    new ResizeObserver(layout).observe(track);
    requestAnimationFrame(() => requestAnimationFrame(() => {
      scale.classList.remove('pre');
      setTimeout(() => scale.classList.remove('drop'), 1800);
    }));
  }

  /* ---- details: open on wide screens, closed on a phone ---- */
  const wide = matchMedia('(min-width: 900px)');
  const syncDetails = () => $$('details[data-auto]').forEach((d) => { d.open = wide.matches; });
  if ($$('details[data-auto]').length) { syncDetails(); }

  /* ---- confirm steps: the final button wakes after the wait the server renders
          in data-confirm-seconds (config [app].confirm_seconds), and, when the panel
          has an input with data-word, only once that word is typed. Without JS the
          panel is open and its form simply submits. ---- */
  $$('[data-confirm]').forEach((btn) => {
    const panel = document.getElementById(btn.dataset.confirm);
    if (!panel) return;
    const yes = $('[data-yes]', panel), no = $('[data-no]', panel);
    if (!yes || !no) return;
    const word = $('[data-word]', panel);
    const label = yes.textContent;
    const secs = parseInt(panel.dataset.confirmSeconds || btn.dataset.confirmSeconds || '', 10);
    let timer, waited = false;
    const typed = () => !word || word.value === word.dataset.word;
    const sync = () => { yes.disabled = !(waited && typed()); };
    const close = () => {
      clearInterval(timer); waited = false;
      panel.classList.remove('is-open'); yes.disabled = true; yes.textContent = label;
      if (word) word.value = '';
      btn.setAttribute('aria-expanded', 'false'); btn.focus();
    };
    btn.setAttribute('aria-expanded', 'false');
    if (word) word.addEventListener('input', sync);
    btn.addEventListener('click', () => {
      panel.classList.add('is-open'); btn.setAttribute('aria-expanded', 'true');
      clearInterval(timer);
      let n = isNaN(secs) ? 0 : secs;
      waited = n <= 0;
      yes.textContent = label;
      sync();
      if (n <= 0) { (word || no).focus(); return; }
      yes.textContent = label + ' (' + n + ')';
      timer = setInterval(() => {
        n--;
        if (n <= 0) { clearInterval(timer); waited = true; yes.textContent = label; sync(); if (!word) yes.focus(); }
        else yes.textContent = label + ' (' + n + ')';
      }, 1000);
      (word || no).focus();
    });
    no.addEventListener('click', (e) => { e.preventDefault(); close(); });
  });

  /* ---- notices and the Undo toast: the toast slides in once; the x hides a toast or removes a notice ---- */
  const toast = $('.toast');
  if (toast) requestAnimationFrame(() => requestAnimationFrame(() => toast.classList.add('is-on')));
  $$('[data-dismiss]').forEach((b) => b.addEventListener('click', () => {
    const box = b.closest('.toast, .notice');
    if (!box) return;
    if (box.classList.contains('toast')) box.classList.remove('is-on'); else box.remove();
  }));

  /* ---- one send: a form in the sign-in card turns its buttons off after the first submit, so a double click sends once.
          The delay lets the browser read which button was pressed first. The buttons come back after RETRY_MS (a stuck
          request must not lock the page; 5 seconds is a presentation choice, not a product setting) and when the page is
          shown again from the browser's back/forward cache. ---- */
  const RETRY_MS = 5000;
  $$('.signin__card form:not([data-autosubmit])').forEach((f) => {
    const buttons = () => $$('button[type="submit"]', f);
    const busy = (on) => buttons().forEach((b) => { b.disabled = on; if (on) b.setAttribute('aria-busy', 'true'); else b.removeAttribute('aria-busy'); });
    f.addEventListener('submit', () => { setTimeout(() => busy(true), 0); setTimeout(() => busy(false), RETRY_MS); });
    addEventListener('pageshow', () => busy(false));
  });

  /* ---- connect handoff: the form with data-autosubmit posts itself once; its button is the fallback ---- */
  $$('[data-autosubmit]').forEach((f) => { if (f.tagName === 'FORM') f.submit(); });

  /* ---- copy button: copies the text of the element named in data-copy, then a check shows for 1.5 s ---- */
  $$('[data-copy]').forEach((b) => b.addEventListener('click', () => {
    const src = document.getElementById(b.dataset.copy);
    if (src && navigator.clipboard) navigator.clipboard.writeText(src.textContent.trim()).catch(() => {});
    const was = [...b.childNodes];
    const ns = 'http://www.w3.org/2000/svg';
    const svg = document.createElementNS(ns, 'svg'); svg.setAttribute('class', 'i'); svg.setAttribute('aria-hidden', 'true');
    const use = document.createElementNS(ns, 'use'); use.setAttribute('href', '#i-check'); svg.append(use);
    b.replaceChildren(svg, 'Copied');
    setTimeout(() => { b.replaceChildren(...was); }, 1500);
  }));
})();
