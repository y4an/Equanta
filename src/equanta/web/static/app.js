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
    // while the sheet is open: focus goes into it, Tab stays among its links and the close button (the button is
    // last) and every Tab is steered here, because other bar controls sit between them in the page. The page
    // behind is inert. Closing with Esc or the button puts focus back on the button.
    const FOCUSABLE = 'a[href], button:not([disabled]), input:not([disabled]), select, textarea, [tabindex]:not([tabindex="-1"])';
    const behind = $$('main, footer');
    // only links that are drawn: one that is display:none cannot take focus
    const items = () => [...$$(FOCUSABLE, links).filter((el) => el.getClientRects().length), tog];
    const isOpen = () => links.classList.contains('is-open');
    const set = (open, giveBack = false) => {
      tog.setAttribute('aria-expanded', String(open));
      links.classList.toggle('is-open', open);
      behind.forEach((el) => { el.inert = open; });
      if (open) {
        items()[0].focus();
        // if the browser has not yet made the sheet visible, try once more on the next frame
        if (document.activeElement !== items()[0]) requestAnimationFrame(() => items()[0].focus());
      } else if (giveBack) tog.focus();
    };
    tog.addEventListener('click', () => set(tog.getAttribute('aria-expanded') !== 'true', true));
    links.addEventListener('click', (e) => { if (e.target.closest('a')) set(false); });
    document.addEventListener('keydown', (e) => {
      if (!isOpen()) return;
      if (e.key === 'Escape') { set(false, true); return; }
      if (e.key !== 'Tab') return;
      const all = items(), at = all.indexOf(document.activeElement);
      const next = at === -1 ? (e.shiftKey ? all.length - 1 : 0) : (at + (e.shiftKey ? -1 : 1) + all.length) % all.length;
      e.preventDefault();
      all[next].focus();
    });
    // the sheet only exists below the nav's phone width (style.css, 759px); wider, it must not keep the page inert
    matchMedia('(min-width: 760px)').addEventListener('change', () => set(false));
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

  /* ---- Portfolio: the score chart, filters, sort ---- */
  const chart = $('[data-scorechart]');
  if (chart) {
    const rows = $$('.row');
    const list = $('.rows__list');
    const items = $$('.crow', chart);
    const clist = $('.scorechart__list', chart);
    const ticks = $$('[data-ticks]', chart);
    const more = $('[data-more]', chart);
    const cap = items.filter((li) => !li.hasAttribute('data-extra')).length;
    const two = chart.dataset.two === 'yes';
    const state = { mode: two ? 'full' : 'paper', verdict: 'all', status: 'all', industry: 'all', sort: 'rank' };
    const num = (r, k) => { const v = parseFloat(r.dataset[k]); return isNaN(v) ? null : v; };

    const visible = (r) => {
      const v = state.verdict;
      if (v === 'data') { if (r.dataset.clean !== 'no') return false; }
      else if (v !== 'all' && r.dataset.verdict !== v) return false;
      if (state.status !== 'all' && r.dataset.status !== state.status) return false;
      if (state.industry !== 'all' && r.dataset.industry !== state.industry) return false;
      return true;
    };

    // The chart: order the rows like the list below, put each dot on the
    // axis range the server sent for this score, and draw the tick labels.
    const draw = () => {
      const m = state.mode;
      chart.dataset.show = m;
      const [lo, hi, step] = chart.dataset['axis' + m[0].toUpperCase() + m.slice(1)].split(' ').map(Number);
      const key = (li) => num(li, m);
      // the list's own order: Full picture is the rank order; On paper keeps clean rows first
      const dirty = (li) => (li.dataset.dash === 'yes' ? 1 : 0);
      const sorted = [...items].sort(m === 'full'
        ? (p, q) => num(p, 'rank') - num(q, 'rank')
        : (p, q) => dirty(p) - dirty(q) || (key(q) ?? -1) - (key(p) ?? -1) || num(p, 'rank') - num(q, 'rank'));
      const span = hi - lo;
      sorted.forEach((li, i) => {
        clist.append(li);
        const v = key(li);
        li.classList.toggle('is-na', v === null);
        li.style.setProperty('--x', v === null ? 0 : (((v - lo) / span) * 100).toFixed(2));
        li.toggleAttribute('data-extra', i >= cap);
      });
      // the divider goes before the first row that needs better data, and hides with that row
      const div = $('.scorechart__divider', chart);
      const firstDirty = sorted.findIndex((li) => dirty(li));
      if (div && firstDirty >= 0) {
        clist.insertBefore(div, sorted[firstDirty]);
        div.toggleAttribute('data-extra', firstDirty >= cap);
      }
      const first = Math.ceil(lo / step) * step;
      ticks.forEach((t) => {
        t.replaceChildren();
        for (let v = first; v <= hi; v += step) {
          const s = document.createElement('span');
          s.textContent = String(v);
          s.style.setProperty('--x', (((v - lo) / span) * 100).toFixed(2));
          t.append(s);
        }
      });
      chart.style.setProperty('--off', (((first - lo) / span) * 100).toFixed(3));
      chart.style.setProperty('--stp', ((step / span) * 100).toFixed(3));
      $$('[data-info]', chart).forEach((d) => { d.hidden = d.dataset.info !== m; });
    };
    const measure = () => {
      const t = ticks[0];
      if (t) chart.style.setProperty('--tw', t.getBoundingClientRect().width + 'px');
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
    };

    // controls
    $$('[data-mode]', chart).forEach((b) => b.addEventListener('click', () => {
      state.mode = b.dataset.mode;
      $$('[data-mode]', chart).forEach((x) => x.setAttribute('aria-pressed', String(x === b)));
      draw();
    }));
    if (more) more.addEventListener('click', () => {
      const all = !chart.classList.contains('is-all');
      chart.classList.toggle('is-all', all);
      more.setAttribute('aria-expanded', String(all));
      more.textContent = all ? more.dataset.top : more.dataset.all;
    });
    $$('.fchip').forEach((b) => b.addEventListener('click', () => {
      state.verdict = b.dataset.v;
      $$('.fchip').forEach((x) => x.setAttribute('aria-pressed', String(x === b)));
      apply();
    }));
    const sel = (id, key) => { const el = $(id); if (el) el.addEventListener('change', (e) => { state[key] = e.target.value; apply(); }); };
    sel('#f-status', 'status'); sel('#f-industry', 'industry'); sel('#f-sort', 'sort');

    draw(); apply(); measure();
    new ResizeObserver(measure).observe(ticks[0]);
    // dots slide out to their places once the first frame is painted
    requestAnimationFrame(() => requestAnimationFrame(() => chart.classList.add('is-ready')));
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
  const showPassword = (b, on) => {
    const field = document.getElementById(b.getAttribute('aria-controls'));
    if (!field) return;
    field.type = on ? 'text' : 'password';
    b.setAttribute('aria-pressed', String(on));
  };
  $$('.signin__card form:not([data-autosubmit])').forEach((f) => {
    const buttons = () => $$('button[type="submit"]', f);
    const busy = (on, who) => buttons().forEach((b) => {
      b.disabled = on || b.getAttribute('data-locked') !== null;  // a lockout keeps its button off until it ends
      if (on) b.setAttribute('aria-busy', 'true'); else b.removeAttribute('aria-busy');
      // only the pressed button changes its words; the others just switch off
      if (on && b === who && b.dataset.busy) { if (!b.dataset.was) b.dataset.was = b.textContent; b.textContent = b.dataset.busy; }
      else if (!on && b.dataset.was) { b.textContent = b.dataset.was; b.removeAttribute('data-was'); }
    });
    f.addEventListener('submit', (ev) => {
      const who = ev.submitter;
      $$('.pw__toggle', f).forEach((t) => showPassword(t, false));  // the password is sent as a password, not as text
      setTimeout(() => busy(true, who), 0);
      setTimeout(() => busy(false), RETRY_MS);
    });
    addEventListener('pageshow', () => busy(false));
  });

  /* ---- sign-in lockout: the server writes the seconds left in data-retry-in and sends the Sign in button off.
          The words count down on screen every second (hidden from screen readers); a second copy for them changes
          only every ANNOUNCE_S seconds and at the end, so the polite live region is not read out every second.
          The end time is fixed when the page loads, so a slow or paused timer cannot make it drift.
          TICK_MS and ANNOUNCE_S are presentation choices, not product settings. ---- */
  const TICK_MS = 1000, ANNOUNCE_S = 15, SECONDS = 60;
  $$('[data-retry-in]').forEach((box) => {
    const total = parseInt(box.getAttribute('data-retry-in'), 10);
    if (!(total > 0)) return;
    const end = Date.now() + total * 1000;
    const held = $$('button[data-locked]');
    const clock = (s) => Math.floor(s / SECONDS) + ':' + String(s % SECONDS).padStart(2, '0');
    const spoken = (s) => {
      const m = Math.floor(s / SECONDS), r = s % SECONDS;
      const part = (n, w) => n + ' ' + w + (n === 1 ? '' : 's');
      return 'Too many tries. Try again in ' + [m ? part(m, 'minute') : '', r ? part(r, 'second') : ''].filter(Boolean).join(' ') + '.';
    };
    const seen = document.createElement('span'), heard = document.createElement('span');
    seen.setAttribute('aria-hidden', 'true');
    heard.className = 'vh';
    box.textContent = '';
    box.append(seen, heard);
    let announced = -1, timer = 0;
    const tick = () => {
      const left = Math.max(0, Math.ceil((end - Date.now()) / 1000));
      if (left === 0) {
        seen.textContent = heard.textContent = 'You can try again now.';
        held.forEach((b) => { b.disabled = false; b.removeAttribute('data-locked'); });
        clearInterval(timer);
        return;
      }
      seen.textContent = 'Too many tries. Try again in ' + clock(left);
      const slot = Math.ceil(left / ANNOUNCE_S);
      if (slot !== announced) { announced = slot; heard.textContent = spoken(slot * ANNOUNCE_S); }
    };
    tick();
    timer = setInterval(tick, TICK_MS);
  });

  /* ---- next steps: every [data-due] tag and the Next up panel are judged on the visitor's own date, so a day
          never shifts near midnight. The server only writes the ISO date and a plain "Due 12 Dec" fallback. ---- */
  const dayText = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
  const nowDay = new Date();
  const todayIso = dayText(nowDay);
  $$('[data-due]').forEach((el) => {
    const due = el.dataset.due, was = el.dataset.was || due;
    if (due < todayIso) { el.textContent = 'Overdue'; el.title = `Was due ${was}`; el.classList.add('is-overdue'); }
    else if (due === todayIso) el.textContent = 'Due today';
  });
  $$('[data-nextup]').forEach((box) => {
    const days = Number(box.dataset.soonDays) || 0;
    const last = dayText(new Date(nowDay.getFullYear(), nowDay.getMonth(), nowDay.getDate() + days));
    const list = $('[data-nextup-list]', box), none = $('[data-nextup-empty]', box);
    let shown = 0;
    $$('li[data-day]', list || box).forEach((li) => {
      const past = li.dataset.day > last;
      li.hidden = past;
      if (!past) shown += 1;
    });
    if (list) list.hidden = shown === 0;
    if (none) none.hidden = shown !== 0;
  });

  /* ---- show password: a real button beside the field. aria-pressed says whether the password is shown.
          It goes back to hidden when the form is sent and when the page is shown again from the browser's
          back/forward cache. ---- */
  $$('.pw__toggle').forEach((b) => {
    b.addEventListener('click', () => showPassword(b, b.getAttribute('aria-pressed') !== 'true'));
    addEventListener('pageshow', () => showPassword(b, false));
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
