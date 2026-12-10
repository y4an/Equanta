"""Settings: the assumptions behind every score, keys, your data, sign out.

Pure function. Every value comes from the Config it is given. The tag and
the source beside a value come from `notes` (see assumptions.notes_from_toml);
without notes the page shows the values alone.
"""

import re
from urllib.parse import quote

from ...changes import nice_date
from ...config import Config
from ...criteria import Criteria
from ...models import gloss, pct_text
from ...ratings import FACTOR_LABELS, RATED_FACTORS
from ...report import money
from ...scoring import industry_name
from .common import DELETE_ACCOUNT_PHRASE, e, icon, notice as notice_html, plural
from .fit import CASH_UNREADABLE, UNREADABLE
from .layout import page

DELETE_WORD = "delete"  # typed to confirm Delete all data; the server checks the same word

Notes = dict[str, tuple[str, str]]


# The notes are read from the settings file's own comments, which name raw keys and file terms. These swap
# those for plain words on the page only; the file and its keys are not touched.
PLAIN = (
    (re.compile(r'"prime_plus" \(tiered by loan size\) or "fixed"\.?\s*'), ""),
    (re.compile(r'"scaled" or "fixed"\.?\s*'), ""),
    (re.compile(r"Tiers are checked in order; the first with loan <= up_to wins\."),
     "A loan gets the first tier it fits, working up from the smallest (loans up to the amount shown)."),
    (re.compile(r"\(SOP 50 10 8(?:\.1)?(?:,[^)]*)?\)"), "(in the SBA's lending rulebook)"),
    (re.compile(r"(?:SBA )?SOP 50 10 8(?:\.1)?(?:, Appendix \d+(?: \([^)]*\))?)?"), "the SBA's lending rulebook"),
    (re.compile(r"The v0\.1 spec left the note out \(false\); v0\.2 counts it\. true: DSCR counts the note's payments "
                r"\(after standby\)\. Memo also shows bank-only DSCR\."),
     "The original spec left the note out."),  # the rest of the sentence follows the real setting (_seller_note)
    (re.compile(r'Used when mode = "fixed", or revenue is missing\.?'),
     "Used only when a fixed salary is chosen, or when revenue is missing."),
    (re.compile(r'Used when mode = "fixed"\.?'), "Used only when a fixed rate is chosen."),
)


def _plain(text: str) -> str:
    for pattern, words in PLAIN:
        text = pattern.sub(words, text)
    return gloss(text)


def _sentence(text: str) -> str:
    text = _plain(text).strip().rstrip(":;,").strip()
    if not text:
        return ""
    text = text[0].upper() + text[1:]
    return text if text.endswith((".", "!", "?")) else text + "."


def _pct(x: float) -> str:
    return pct_text(x)


def _when(text: str) -> str:
    # "2026-11-26" or "2026-11-26T10:00:00Z" as "26 Nov 2026"
    return nice_date(text[:10]) if re.match(r"\d{4}-\d{2}-\d{2}", text) else text


def _industry(name: str) -> str:
    out = industry_name(name)
    return out[:1].upper() + out[1:] if out and out[0].islower() else out


def _same_idea(desc: str, sentence: str) -> bool:
    # the sentence adds nothing when all its words are already in the description;
    # a sentence that says more (a source, a number) is kept
    wa, wb = (set(re.findall(r"[a-z0-9]+", t.lower())) - {"the", "a", "an"} for t in (desc, sentence))
    return bool(wa and wb) and wb <= wa


def _without_repeat(desc: str, source: str) -> str:
    """The source note, minus any sentence that repeats the row's description."""
    if not desc:
        return source
    sentences = re.split(r"(?<=[.!?])\s+", source)
    return " ".join(x for x in sentences if not _same_idea(desc, x))


def _tag_chip(notes: Notes | None, key: str) -> str:
    if not notes or not notes.get(key, ("", ""))[0]:
        return ""
    return f'<span class="chip chip--src">{e(notes[key][0])}</span>'


def _note(notes: Notes | None, key: str) -> str:
    return notes[key][1] if notes and key in notes else ""


def _row(label: str, value: str, desc: str, notes: Notes | None, key: str = "") -> str:
    """One setting: its name, its real value, what it does, and where it came from."""
    # only a tagged note says where a value came from; the rest is the file's own jotting
    source = _sentence(_note(notes, key)) if notes and notes.get(key, ("", ""))[0] else ""
    source = _without_repeat(desc, source)
    label, desc = gloss(label), gloss(desc)
    parts = [e(desc)] if desc else []
    if source:
        parts.append(f'<span class="srcnote">{e(source)}</span>')
    chip = _tag_chip(notes, key)
    return (f'<div><dt>{e(label)}</dt><dd class="v">{e(value)}</dd>'
            f'<dd class="n">{" ".join(parts)} {chip}</dd></div>')


def _group(title: str, tag: str, body: str, open_: bool = False) -> str:
    return (f'<details class="acc"{" open" if open_ else ""}><summary>{e(title)}<span class="tag">{e(tag)}</span>'
            f'<span class="chev">{icon("chev")}</span></summary><div class="acc__body">{body}</div></details>')


def _section_note(notes: Notes | None, key: str) -> str:
    # a table's own note, with its tag, as a line under the group
    if not notes or key not in notes:
        return ""
    tag, text = notes[key]
    chip = f'<span class="chip chip--src">{e(tag)}</span> ' if tag else ""
    body = f"{e(_sentence(text))}" if text else ""
    return f'<p class="small muted mt-12">{chip}{body}</p>' if (chip or body) else ""


# --- the groups ------------------------------------------------------------------------------

def _bank_loan(cfg: Config, notes: Notes | None) -> str:
    a, lr = cfg.assumptions, cfg.loan_rate
    rows = [
        _row("Cash down", _pct(a.down_payment), "Share of the price paid in cash.", notes, "assumptions.down_payment"),
        _row("Loan term", f"{a.term_years:g} years", "Years the bank loan is paid over.", notes, "assumptions.term_years"),
        _row("Loan cover floor (DSCR)", f"{a.dscr_threshold:g}×", "A red flag below this.", notes, "assumptions.dscr_threshold"),
    ]
    tiers = ""
    if lr.mode == "fixed":
        rows.append(_row("Fixed interest rate", f"{lr.fixed_rate:.2%}", "One rate for every loan size.", notes, "loan_rate.fixed_rate"))
    else:
        rows.append(_row("Interest rate", "Prime plus a spread", "Prime plus a spread that depends on the loan size (below).",
                         notes, "loan_rate.mode"))
        checked = f" Last checked {_when(str(lr.prime_checked))}; every memo shows that date." if lr.prime_checked else ""
        rows.append(_row("Prime rate", f"{lr.prime_rate:.2%}", checked.strip(), notes, "loan_rate.prime_rate"))
        body, prev = [], None
        for t in lr.tiers:
            label = f"Bank loan up to {money(t.up_to)}" if t.up_to != float("inf") else \
                (f"Above {money(prev)}" if prev is not None else "Any loan size")
            body.append(f'<tr><td>{e(label)}</td><td class="num">+{t.spread:.2%}</td>'
                        f'<td class="num">{lr.prime_rate + t.spread:.2%}</td></tr>')
            prev = t.up_to
        tiers = ('<div class="tblwrap"><table class="tbl mt-16"><thead><tr><th>Bank loan size</th>'
                 '<th class="r">Spread over prime</th><th class="r">Rate used</th></tr></thead>'
                 f'<tbody>{"".join(body)}</tbody></table></div>' + _section_note(notes, "loan_rate.tiers"))
    if lr.mode == "fixed":
        tag = f"{_pct(a.down_payment)} down · {a.term_years:g} years · {lr.fixed_rate:.2%}"
    else:
        tag = f"{_pct(a.down_payment)} down · {a.term_years:g} years · cover {a.dscr_threshold:g}×"
    return _group("Bank loan", tag, f'<dl class="kv">{"".join(rows)}</dl>{tiers}', open_=True)


def _seller_note(cfg: Config, notes: Notes | None) -> str:
    s = cfg.seller_note
    key = "seller_note.include_in_dscr"
    if notes and notes.get(key, ("", ""))[0]:  # the plain sentence follows the real value, not a fixed claim
        tag, text = notes[key]
        notes = {**notes, key: (tag, f"{text} " + ("This setting now counts it once its standby period ends." if s.include_in_dscr
                                                  else "This setting still leaves it out."))}
    rows = [
        _row("Seller note rate", f"{s.annual_rate:.2%}", "Yearly interest on the seller's note.", notes, "seller_note.annual_rate"),
        _row("Seller note term", f"{s.term_years:g} years", "Amortized like the bank loan.", notes, "seller_note.term_years"),
        _row("Standby period", f"{s.standby_years:g} years", "Years the note is not paid.", notes, "seller_note.standby_years"),
        _row("Counted in DSCR", "Yes" if s.include_in_dscr else "No",
             "Loan cover includes the note's payments. Each memo also shows bank-only cover." if s.include_in_dscr
             else "Loan cover counts only the bank loan.", notes, "seller_note.include_in_dscr"),
    ]
    tag = f"{pct_text(s.annual_rate)} · {s.term_years:g} years · {s.standby_years:g} years standby"
    return _group("Seller note", tag, f'<dl class="kv">{"".join(rows)}</dl>')


def _manager(cfg: Config, notes: Notes | None) -> str:
    m = cfg.manager_salary
    if m.mode == "fixed":
        rows = [_row("Manager pay", money(m.fixed), "A fixed amount for every listing.", notes, "manager_salary.fixed")]
        tag = f"{money(m.fixed)} fixed"
    else:
        rows = [
            _row("Manager pay", "Scaled", "Replacement manager cost is a share of revenue, kept between a floor and a cap.",
                 notes, "manager_salary.mode"),
            _row("Share of revenue", _pct(m.pct_of_revenue), "", notes, "manager_salary.pct_of_revenue"),
            _row("Floor", money(m.min), "", notes, "manager_salary.min"),
            _row("Cap", money(m.max), "", notes, "manager_salary.max"),
            _row("When revenue is missing", money(m.fixed), "A fixed amount is used instead.", notes, "manager_salary.fixed"),
        ]
        tag = f"{_pct(m.pct_of_revenue)} of revenue · {money(m.min)} to {money(m.max)}"
    return _group("Replacement manager", tag, f'<dl class="kv">{"".join(rows)}</dl>')


def _weights(cfg: Config, notes: Notes | None) -> str:
    w, f = cfg.weights, cfg.factors
    paper = [("Price vs market", w.multiple), ("Cash return", w.cash_return), ("Debt safety", w.dscr),
             ("Risk flags", w.risk), ("Data completeness", w.completeness), ("Industry", w.industry)]
    full = [("On paper", f.paper)] + [(FACTOR_LABELS[k], getattr(f, k)) for k in RATED_FACTORS] \
        + [("Industry fit", f.industry_fit)]

    def grid(items) -> str:
        cells = "".join(f'<div role="listitem"><b>{_pct(x)}</b><span>{e(name)}</span></div>' for name, x in items)
        return f'<div class="wt" role="list">{cells}</div>'

    body = (f'<p class="subh mt-0">On paper</p>{grid(paper)}<p class="subh">Full picture</p>{grid(full)}'
            f'<p class="small muted mt-8">A factor nobody has rated yet counts as {f.unrated_score:g}, '
            "so an unresearched listing never looks better.</p>"
            f'{_section_note(notes, "weights")}{_section_note(notes, "factors")}')
    return _group("Weights", "On paper and Full picture", body)


def _scoring(cfg: Config, notes: Notes | None) -> str:
    s = cfg.scoring
    rows = [
        _row("Price vs market, default", f"{s.multiple_best:g}× to {s.multiple_worst:g}×",
             f"At or under {s.multiple_best:g}× scores 100; at or over {s.multiple_worst:g}× scores 0.", notes, "scoring.multiple_best"),
        _row("Price vs market, with an industry benchmark", f"{s.benchmark_best_ratio:g}× to {s.benchmark_worst_ratio:g}×",
             f"Best is the industry multiple × {s.benchmark_best_ratio:g}; worst is × {s.benchmark_worst_ratio:g}. It is a median or an average, as marked below.",
             notes, "scoring.benchmark_best_ratio"),
        _row("Cash return", f"{_pct(s.cash_return_worst)} to {_pct(s.cash_return_best)}",
             f"{_pct(s.cash_return_worst)} or less scores 0; {_pct(s.cash_return_best)} or more scores 100.",
             notes, "scoring.cash_return_worst"),
        _row("Debt safety (DSCR)", f"{s.dscr_worst:g} to {s.dscr_best:g}",
             f"{s.dscr_worst:g} or less scores 0; {s.dscr_best:g} or more scores 100. No debt at all scores 100.",
             notes, "scoring.dscr_best"),
        _row("Cost of a red flag", f"{s.risk_flag_penalty:g} pts", "Taken off the Risk flags part for each flag.",
             notes, "scoring.risk_flag_penalty"),
        _row("Margin flag", f"{_pct(s.sde_revenue_max)} of revenue",
             f"Default limit on cash flow as a share of revenue. With an industry margin it is that margin × {s.margin_flag_ratio:g}.",
             notes, "scoring.sde_revenue_max"),
        _row("Years in business flag", f"Under {s.min_years:g}", "Fewer years in business is a risk flag.", notes, "scoring.min_years"),
        _row("Suspect cash flow cap", f"{s.suspect_sde_cap:g}", "When the margin flag fires, both scores stop here.",
             notes, "scoring.suspect_sde_cap"),
    ]
    tag = f"{s.multiple_best:g}× to {s.multiple_worst:g}× · {_pct(s.cash_return_worst)} to {_pct(s.cash_return_best)} · {s.dscr_worst:g} to {s.dscr_best:g}"
    return _group("Scoring rules", tag, f'<dl class="kv">{"".join(rows)}</dl>')


def _verdicts(cfg: Config, notes: Notes | None) -> str:
    v, g, st, sa = cfg.verdict, cfg.glance, cfg.stress, cfg.sanity
    rows = [
        _row("Strong on paper", f"{v.move_at:g} and up", "Score at or above this, and clean.", notes, "verdict.move_at"),
        _row("Worth a call", f"{v.call_at:g} and up", "", notes, "verdict.call_at"),
        _row("Keep watching", f"{v.watch_at:g} and up", f"Below {v.watch_at:g} is Likely a pass.", notes, "verdict.watch_at"),
        _row("Ratings needed for Strong on paper", f"{v.min_rated_to_rush} of {len(RATED_FACTORS)}",
             "A saved listing needs this many rated factors for Strong on paper.", notes, "verdict.min_rated_to_rush"),
        _row("At a glance: a plus", f"{g.good_at:g} and up",
             "A part scoring this high is listed under Working in its favour.", notes, "glance.good_at"),
        _row("At a glance: worth checking", f"{g.concern_at:g} and under",
             f"A part scoring this low is listed under Worth checking. {plural(g.max_points, 'point')} a list at most.",
             notes, "glance.concern_at"),
        _row("Earnings cushion", f"{_pct(st.concern_below)} / {_pct(st.good_at)}",
             f"Under {_pct(st.concern_below)} is worth checking; {_pct(st.good_at)} or more is a plus. Display only.",
             notes, "stress.concern_below"),
        _row("Sanity limits", f"{sa.min_multiple:g}× to {sa.max_multiple:g}×",
             f"A multiple outside this range, a price over {sa.max_price_to_revenue:g}× revenue, or over "
             f"{sa.max_years:g} years in business is flagged.", notes, "sanity.min_multiple"),
    ]
    return _group("Verdicts and checks", f"{v.move_at:g} · {v.call_at:g} · {v.watch_at:g}",
                  f'<dl class="kv">{"".join(rows)}</dl>')


def _industries(cfg: Config, notes: Notes | None) -> str:
    rows = []
    for name, ind in cfg.industries.items():
        med = f"{ind.multiple_median:.2f}× ({ind.multiple_basis})" if ind.multiple_median is not None else "—"
        margin = f"{ind.sde_margin_typical:.1%}" if ind.sde_margin_typical is not None else "—"
        rows.append(f'<tr><td>{e(_industry(name))}</td><td class="num">{ind.fit:g}</td>'
                    f'<td class="num">{med}</td><td class="num">{margin}</td></tr>')
    sources = []
    for key, (_, text) in (notes or {}).items():
        if re.fullmatch(r"industries\..+\.sde_margin_typical", key) and text and text not in sources:
            sources.append(text)
    src = f"Margins: {', '.join(sources)}. " if sources else ""
    src += "Each multiple is marked median or average; its source is written beside it in the settings file. "
    foot = (f"{src}The fit scores are your own view. An industry not listed scores {cfg.scoring.industry_default:g}.")
    table = ('<div class="tblwrap"><table class="tbl"><thead><tr><th>Industry</th><th class="r">Your fit (0 to 100)</th>'
             f'<th class="r">{e(gloss("Typical multiple"))}</th><th class="r">Typical margin</th></tr></thead>'
             f'<tbody>{"".join(rows)}</tbody></table></div><p class="small muted mt-8">{e(gloss(foot))}</p>')
    return _group("Industries", f"{len(rows)} listed", table)


def _assumptions(cfg: Config, notes: Notes | None) -> str:
    groups = "".join((_bank_loan(cfg, notes), _seller_note(cfg, notes), _manager(cfg, notes),
                      _weights(cfg, notes), _scoring(cfg, notes), _verdicts(cfg, notes), _industries(cfg, notes)))
    return f"""<section class="block" id="assumptions" aria-labelledby="a-h">
        <h2 id="a-h">Assumptions in use.</h2>
        <p class="lead">Loan terms, manager pay, weights and cutoffs. They are read-only here; they come from the settings file Equanta runs with.</p>
        {groups}
      </section>"""


# --- connect, keys ------------------------------------------------------------------------------------

def _new_key(new_key: str | None) -> str:
    if not new_key:
        return ""
    return f"""<div class="newkey" role="status">
          <p><strong>Your new key. It is shown once.</strong> Copy it now and paste it where it is needed. Equanta keeps only a fingerprint, so a lost key is replaced, never recovered.</p>
          <div class="keyrow"><code id="new-key" class="keyrow__code">{e(new_key)}</code><button class="btn btn--secondary" type="button" data-copy="new-key">{icon("copy")}Copy</button></div>
        </div>"""


def _keys(keys: list[tuple[str, str, str]], csrf: str) -> str:
    if keys:
        items = "".join(
            f'<li><span class="keylist__name">{e(label)}</span><span class="small muted">Created {e(_when(created))}</span>'
            f'<form method="post" action="/settings/keys/{e(quote(key_id, safe=""))}/revoke">'
            f'<input type="hidden" name="csrf" value="{e(csrf)}">'
            f'<button class="btn btn--secondary" type="submit">Revoke</button></form></li>'
            for key_id, label, created in keys)
        listing = f'<ul class="keylist">{items}</ul>'
    else:
        listing = '<p class="muted">No keys yet.</p>'
    return listing


SCREEN_OFF_LINE = "Screening on the site: off (screen on your Mac with Claude Code)"


def _connect(keys: list[tuple[str, str, str]], new_key: str | None, csrf: str, screening: bool = True) -> str:
    if screening:
        lead = "The extension screens the page you are reading. Your Mac runs research with Claude and shows the results here."
        status = card_note = ""
        ext_title, ext_step = "Connect the extension", "Open a listing and press the Equanta button."
    else:
        ext_title, ext_step = "Connect the extension (for later)", "Later: open a listing and press the Equanta button."
        lead = "Your Mac screens and researches with Claude (the Equanta connector) and shows the results here."
        card_note = '<p class="small muted">The extension\'s Screen this page button works once screening on the site is switched on.</p>'
        status = f'\n        <p class="small muted" id="screening-status">{SCREEN_OFF_LINE}</p>'
    return f"""<section class="block" id="connect" aria-labelledby="c-h">
        <h2 id="c-h">Connect the extension and your Mac.</h2>
        <p class="lead">{lead}</p>{status}
        <div class="setcards">
          <article class="setcard">
            <h3>{icon("browser")}{ext_title}</h3>
            <ol class="steps"><li>Install the Equanta extension in your browser.</li><li>Create a key below and paste it into the extension.</li><li>{ext_step}</li></ol>{card_note}
          </article>
          <article class="setcard">
            <h3>{icon("laptop")}Connect your Mac</h3>
            <ol class="steps"><li><span>Run <code>equanta login</code> in Terminal.</span></li><li>Approve it on the page that opens. There is nothing to copy.</li><li>Ask Claude to research a saved listing; the findings appear on its page.</li></ol>
          </article>
          <article class="setcard setcard--wide" aria-labelledby="k-h">
            <h3 id="k-h">{icon("key")}Keys</h3>
            <p class="muted">Create a key for the browser extension and paste it in there. Each key works for one device and can be revoked here, so give it a name you will recognise.</p>
            <p class="muted">Connect the Mac: run <code>equanta login</code> in Terminal. It makes its own key, which then shows in this list; there is nothing to copy.</p>
            {_new_key(new_key)}
            <form class="keyform" method="post" action="/settings/keys">
              <input type="hidden" name="csrf" value="{e(csrf)}">
              <div class="field"><label for="k-label">Key name</label><input class="txt" id="k-label" name="label" type="text" autocomplete="off" required></div>
              <button class="btn" type="submit">{icon("key")}Create key</button>
            </form>
            {_keys(keys, csrf)}
          </article>
        </div>
      </section>"""


# --- what the buyer is looking for ---------------------------------------------------------------------

def _key(name: str) -> str:
    return " ".join(name.split()).casefold()


def industry_choices(cfg: Config, in_portfolio, saved: tuple[str, ...] = ()) -> list[str]:
    """The industries to tick: those in the settings file, those already in the portfolio and any already saved.
    One entry for each name whatever its capitals; sorted. At most `max_industries` are offered (saved ones
    first, then the settings file's, then the portfolio's), so a buyer can never tick more than may be saved."""
    seen: dict[str, str] = {}
    limit = cfg.criteria.industry_max_chars  # a longer name could not be saved, so it is not offered
    for name in [*saved, *cfg.industries, *(n for n in in_portfolio if isinstance(n, str))]:
        shown = _industry(" ".join(name.split()))
        if shown and shown.isprintable() and len(shown) <= limit and len(seen) < cfg.criteria.max_industries:
            seen.setdefault(_key(shown), shown)
    return sorted(seen.values(), key=lambda n: (_key(n), n))


def _criteria_saved(c: Criteria | None) -> str:
    if c is None:
        return '<p class="small muted">Nothing saved yet.</p>'
    parts = []
    if c.max_price is not None:
        parts.append(f"highest asking price {money(c.max_price)}")
    if c.min_cash_flow is not None:
        parts.append(f"least yearly earnings {money(c.min_cash_flow)}")
    if c.industries:
        parts.append("industries " + ", ".join(c.industries))
    if c.max_owner_hours is not None:
        parts.append(f"most owner hours a week {c.max_owner_hours:g}")
    return f'<p class="small">Saved: <strong>{e("; ".join(parts))}</strong></p>'


def _number_text(x: float | None) -> str:
    return "" if x is None else (f"{x:,.0f}" if float(x).is_integer() else f"{x:g}")


def _criteria(c: Criteria | None, cash: float | None, csrf: str, error: str, form: dict | None,
              choices: list[str], unreadable: bool = False) -> str:
    if unreadable:  # not "Nothing saved yet": the saved wishes could not be read, so no form that might overwrite them
        return f"""<section class="block" id="criteria" aria-labelledby="criteria-h">
        <h2 id="criteria-h">What you&#x27;re looking for.</h2>
        <p class="small" role="alert">{icon("alert")}{e(UNREADABLE)}</p>
      </section>"""
    # what was typed comes back on an error; otherwise what is saved
    typed = form or {}
    price = typed["max_price"] if "max_price" in typed else _number_text(c.max_price if c else None)
    flow = typed["min_cash_flow"] if "min_cash_flow" in typed else _number_text(c.min_cash_flow if c else None)
    hours = typed["max_owner_hours"] if "max_owner_hours" in typed else _number_text(c.max_owner_hours if c else None)
    ticked = {_key(n) for n in (typed["industries"] if "industries" in typed else (c.industries if c else ()))}
    boxes = "".join(
        f'<label class="pick"><input type="checkbox" name="industries" value="{e(n)}"'
        f'{" checked" if _key(n) in ticked else ""}><span>{e(n)}</span></label>' for n in choices)
    industries = (f'<fieldset class="field criteriaform__industries"><legend>Industries (tick the ones you want)</legend>'
                  f'<div class="pickgrid">{boxes}</div></fieldset>') if choices else ""
    err = f'<p class="small" role="alert">{icon("alert")}{e(error)}</p>' if error else ""
    clear = ('<button class="btn btn--secondary" type="submit" name="clear" value="1" formnovalidate>Remove all</button>'
             if c is not None else "")
    cash_line = (f'<p class="small mt-16">Your cash: <strong>{money(cash)}</strong>. It also counts toward how each listing fits. '
                 f'Change it under <a class="link" href="#cash">Cash you can put in</a>.</p>' if cash is not None else "")
    return f"""<section class="block" id="criteria" aria-labelledby="criteria-h">
        <h2 id="criteria-h">What you&#x27;re looking for.</h2>
        <p class="lead">Tell Equanta what you want and each listing shows how it fits: <b>✓&nbsp;Meets</b>, <b>✗&nbsp;Misses</b> or <b>?&nbsp;Not stated</b>. Every box is optional. It is display only and never changes a score, a verdict or a red flag. It stays in your own account.</p>
        {_criteria_saved(c)}{err}
        <form class="criteriaform" method="post" action="/settings/criteria#criteria">
          <input type="hidden" name="csrf" value="{e(csrf)}">
          <div class="field"><label for="crit-price">Highest asking price (dollars)</label><input class="txt" id="crit-price" name="max_price" type="text" inputmode="decimal" autocomplete="off" value="{e(price)}"></div>
          <div class="field"><label for="crit-flow">Least yearly earnings (as the listing states them)</label><input class="txt" id="crit-flow" name="min_cash_flow" type="text" inputmode="decimal" autocomplete="off" value="{e(flow)}"></div>
          <div class="field"><label for="crit-hours">Most hours a week the owner works now</label><input class="txt" id="crit-hours" name="max_owner_hours" type="text" inputmode="decimal" autocomplete="off" value="{e(hours)}"></div>
          {industries}
          <div class="btn-row"><button class="btn" type="submit">Save what I&#x27;m looking for</button>{clear}</div>
        </form>
        {cash_line}
      </section>"""


# --- the buyer's cash ----------------------------------------------------------------------------------

def _cash(cash: float | None, csrf: str, error: str, text: str | None, unreadable: bool = False) -> str:
    if unreadable:  # not "Nothing saved yet": the saved cash could not be read, so no form that might overwrite it
        # a message from the save just tried (it may have gone through) still comes first
        err = f'<p class="small" role="alert">{icon("alert")}{e(error)}</p>' if error else ""
        return f"""<section class="block" id="cash" aria-labelledby="cash-h">
        <h2 id="cash-h">Cash you can put in.</h2>
        {err}<p class="small" role="alert">{icon("alert")}{e(CASH_UNREADABLE)}</p>
      </section>"""
    shown = text if text is not None else ("" if cash is None else f"{cash:,.0f}")
    saved = (f'<p class="small">Saved: <strong>{money(cash)}</strong></p>' if cash is not None
             else '<p class="small muted">Nothing saved yet.</p>')
    err = f'<p class="small" role="alert">{icon("alert")}{e(error)}</p>' if error else ""
    clear = ('<button class="btn btn--secondary" type="submit" name="clear" value="1" formnovalidate>Remove it</button>'
             if cash is not None else "")
    return f"""<section class="block" id="cash" aria-labelledby="cash-h">
        <h2 id="cash-h">Cash you can put in.</h2>
        <p class="lead">Each saved listing's "Can you afford it?" panel uses it to show what your cash covers. It stays in your own account. It never appears in a memo, an export or the public sample.</p>
        {saved}{err}
        <form class="cashform" method="post" action="/settings/cash#cash">
          <input type="hidden" name="csrf" value="{e(csrf)}">
          <div class="field"><label for="cash-in">Cash you can put in (dollars)</label><input class="txt" id="cash-in" name="cash" type="text" inputmode="decimal" autocomplete="off" value="{e(shown)}"></div>
          <div class="btn-row"><button class="btn" type="submit">Save cash</button>{clear}</div>
        </form>
      </section>"""


# --- the weekly email ----------------------------------------------------------------------------------

def _weekly(on: bool | None, csrf: str, error: str) -> str:
    # on is None when the switch could not be read; the page then says so and offers no button
    if on is None:
        state, form = '<p class="small muted" role="alert">The switch can\'t be read right now. Try again in a moment.</p>', ""
    else:
        state = f'<p class="small">The weekly email is <strong>{"on" if on else "off"}</strong>.</p>'
        button = (('<button class="btn btn--secondary" type="submit" name="weekly" value="off">Turn it off</button>') if on
                  else '<button class="btn" type="submit" name="weekly" value="on">Turn on the weekly email</button>')
        form = f"""<form class="weeklyform" method="post" action="/settings/weekly-email#weekly">
          <input type="hidden" name="csrf" value="{e(csrf)}">
          <div class="btn-row">{button}</div>
        </form>"""
    err = f'<p class="small" role="alert">{icon("alert")}{e(error)}</p>' if error else ""
    return f"""<section class="block" id="weekly" aria-labelledby="weekly-h">
        <h2 id="weekly-h">Weekly email.</h2>
        <p class="lead">One short email a week, to the address you sign in with, about your own portfolio: next steps that are due, price drops, new listings, listings no longer on sale, and pages waiting for Claude. A week with nothing to say sends nothing. Price drops show only when you rechecked the listing on your Mac. It is off until you turn it on, and nobody else gets it.</p>
        {state}{err}
        {form}
      </section>"""


# --- data and account ------------------------------------------------------------------------------------

def _data(csrf: str, cfg: Config, owner: bool) -> str:
    # the early-access list holds other people's emails, so only owners get the link
    early = f"""
          <div class="data-row"><div><h3>Early-access list</h3><p class="muted">The emails of people who asked on the public page to hear when Equanta opens, as a CSV file.</p></div><a class="btn" href="/settings/early-access.csv">{icon("dl")}Download the list</a></div>""" if owner else ""
    usage = f"""
          <div class="data-row"><div><h3>Usage</h3><p class="muted">How many screens, sign-ins and errors the whole site had this month and last, and day by day. Counts only.</p></div><a class="btn" href="/settings/usage">{icon("go")}See usage</a></div>""" if owner else ""
    return f"""<section class="block" id="data" aria-labelledby="d-h">
        <h2 id="d-h">Your data.</h2>
        <p class="lead">Everything saved lives in your account: listings, quotes, notes, ratings and research.</p>
        <div>
          <div class="data-row"><div><h3>Download everything</h3><p class="muted">One file with every saved listing, note, rating and research finding.</p></div><a class="btn" href="/export">{icon("dl")}Download everything</a></div>{early}{usage}
          <div class="data-row data-row--stack"><div class="data-row__head"><div><h3 class="danger-h">Delete all data</h3><p class="muted">Removes every saved listing and its history from your online portfolio. This cannot be undone. Your account, keys and sign-in stay, and the copy on your Mac stays as it is. To remove the account itself, use Delete my account below.</p></div><button class="btn btn--danger" type="button" data-confirm="del">{icon("trash")}Delete all data</button></div>
            <form class="confirm confirm--danger" id="del" data-confirm-seconds="{cfg.app.confirm_seconds}" method="post" action="/settings/delete-all">
              <input type="hidden" name="csrf" value="{e(csrf)}">
              <p><strong>Delete every listing you saved online?</strong> This cannot be undone. Your account stays. Download everything first if you want a copy. The copy on your Mac is not touched.</p>
              <div class="field"><label for="del-word">Type {DELETE_WORD} to confirm</label><input class="txt" id="del-word" name="confirm" type="text" autocomplete="off" autocapitalize="off" spellcheck="false" required pattern="{DELETE_WORD}" data-word="{DELETE_WORD}"></div>
              <div class="btn-row"><button class="btn btn--danger" type="submit" data-yes>Yes, delete my listings</button><button class="btn btn--secondary" type="button" data-no>Keep my data</button></div>
            </form>
          </div>
        </div>
      </section>"""


def _account(account: str, csrf: str, cfg: Config) -> str:
    return f"""<section class="block block--last" id="account" aria-labelledby="ac-h">
        <h2 id="ac-h">Account.</h2>
        <div class="data-row mt-24"><div><h3>Sign out</h3><p class="muted">Signed in as {e(account)}. You will need your sign-in details to come back.</p></div>
          <form method="post" action="/signout"><input type="hidden" name="csrf" value="{e(csrf)}"><button class="btn btn--line" type="submit">{icon("out")}Sign out</button></form></div>
        <div class="data-row data-row--stack"><div class="data-row__head"><div><h3 class="danger-h">Delete my account</h3><p class="muted">Deletes your account and everything online that belongs to it: your saved listings, every key (including ones you revoked), your usage counts and your sign-in. You are signed out. Signing in again later starts a new, empty account. This cannot be undone. The copy on your Mac is not touched.</p></div><button class="btn btn--danger" type="button" data-confirm="delacct">{icon("trash")}Delete my account</button></div>
          <form class="confirm confirm--danger" id="delacct" data-confirm-seconds="{cfg.app.confirm_seconds}" method="post" action="/settings/delete-account">
            <input type="hidden" name="csrf" value="{e(csrf)}">
            <p><strong>Delete your account?</strong> This cannot be undone. Download everything first if you want a copy. The Equanta folder on your Mac is not touched; it is your own files.</p>
            <div class="field"><label for="delacct-word">Type {DELETE_ACCOUNT_PHRASE} to confirm</label><input class="txt" id="delacct-word" name="confirm" type="text" autocomplete="off" autocapitalize="off" spellcheck="false" required pattern="{DELETE_ACCOUNT_PHRASE}" data-word="{DELETE_ACCOUNT_PHRASE}"></div>
            <div class="btn-row"><button class="btn btn--danger" type="submit" data-yes>Yes, delete my account</button><button class="btn btn--secondary" type="button" data-no>Keep my account</button></div>
          </form>
        </div>
      </section>"""


def render(cfg: Config, keys: list[tuple[str, str, str]], new_key: str | None, *, notes: Notes | None = None,
           notice: str = "", nonce: str, csrf: str, account: str, tag: str = "", owner: bool = False,
           screening: bool = True, cash: float | None = None, cash_error: str = "",
           cash_text: str | None = None, weekly: bool | None = False, weekly_error: str = "",
           criteria: Criteria | None = None, criteria_error: str = "", criteria_form: dict | None = None,
           portfolio_industries=(), criteria_unreadable: bool = False, cash_unreadable: bool = False) -> str:
    """Settings. `keys` is (key id, name, created date); `new_key` is shown once. `owner` adds the early-access download and the Usage link.
    `weekly` is whether the weekly email is on (None: it could not be read)."""
    body = f"""<section class="phead" data-enter aria-labelledby="s-h">
  <div class="wrap">
    {notice_html(notice)}
    <span class="label fade">Settings</span>
    <h1 class="h1-page" id="s-h" data-split>The assumptions behind every score.</h1>
    <p class="lead fade mt-24">The settings behind every score are read-only for now; your cash, Mac keys and account controls are below. Every number in the assumptions is read from the settings Equanta runs with. Each number shows where it comes from: a source, your choice, the original spec, or an assumption.</p>
    <p class="small muted mt-16" id="s-account">Account: <strong>{e(account)}</strong></p>
  </div>
</section>

<section class="section pt-0">
  <div class="wrap settings">
    <nav class="sidenav" aria-label="On this page"><a href="#assumptions">Assumptions</a><a href="#criteria">What you're looking for</a><a href="#cash">Your cash</a><a href="#weekly">Weekly email</a><a href="#connect">Connect</a><a href="#data">Your data</a><a href="#account">Account</a></nav>
    <div>
      {_assumptions(cfg, notes)}
      {_criteria(criteria, cash, csrf, criteria_error, criteria_form, industry_choices(cfg, portfolio_industries, criteria.industries if criteria else ()), criteria_unreadable)}
      {_cash(cash, csrf, cash_error, cash_text, cash_unreadable)}
      {_weekly(weekly, csrf, weekly_error)}
      {_connect(keys, new_key, csrf, screening)}
      {_data(csrf, cfg, owner)}
      {_account(account, csrf, cfg)}
    </div>
  </div>
</section>"""
    return page("The assumptions behind every score", "settings", body, nonce=nonce, csrf=csrf,
                account=account, tag=tag)
