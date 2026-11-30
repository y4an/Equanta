"""The public sample memo: one made-up listing, worked through the real pipeline.

Open to everyone, no sign-in and no email. The listing is a made-up row (the same one as in
fixtures/sample_listings.csv, which a test checks), read by ingest.parse_row, scored by
scoring.score_listing and written up here. Nothing on the page is a typed-in result: every figure
comes from those functions and from the settings (config.toml), so the page cannot drift from what
the product shows.
"""

from dataclasses import dataclass, replace
from decimal import ROUND_HALF_UP, Decimal

from ...config import Config
from ...glance import glance
from ...ingest import parse_row
from ...models import Listing, Metrics, ScorePart, ScoreResult
from ...ratings import NOT_RATED
from ...report import DISCLAIMER, money, ratio
from ...scoring import CASH, DEBT, PRICE, factor_parts, score_listing
from ...stress import stress_cell, stress_sentence
from ...verdict import verdict
from .common import e
from .marketing import document, footer

TITLE = "Sample memo · Equanta"
DESCRIPTION = ("Read a whole Equanta memo on a made-up business: the numbers, the loan math, both scores, "
               "the red flags and what to ask the seller. Screening only, not financial advice.")

# The made-up listing, as the CSV row reads (tests/test_web_sample.py compares it with the fixture file).
SAMPLE_ROW = {
    "name": "Sample Co B - Residential Plumbing",
    "asking_price": "450000",
    "revenue": "900000",
    "sde": "160000",
    "industry": "Plumbing",
    "years_in_business": "12",
    "reason_for_sale": "Relocating out of state",
    "seller_financing_pct": "",
}

PLAIN_NAMES = {  # the score's own part names, with the plain words first
    PRICE: "Price vs market (price ÷ yearly earnings)",
    CASH: "Cash return",
    DEBT: "Debt safety (loan cover, DSCR)",
}

NUM = ' class="sx-n"'  # right-aligns a column of figures

# One question per buyer factor that has not been rated yet (words only; no figures).
FACTOR_QUESTIONS = {
    "Hands-off": ("What does the owner do in a normal week, and who would do it after the sale?",
                  "A buyer who wants to stay hands-off needs to know how much of the business is the owner."),
    "Risk exposure": ("Which customer, supplier or employee could the business least afford to lose?",
                      "One big dependency is the usual way a healthy-looking business turns risky."),
    "Revenue durability": ("How much of last year's sales came from repeat customers or contracts?",
                           "Repeat work lasts; one-off jobs have to be won again."),
    "Claims hold up": ("Can you show me bank statements that match the sales and earnings on the listing?",
                       "The listing is the seller's own account. Statements are how you check it."),
}


@dataclass(frozen=True)
class Sample:
    listing: Listing
    result: ScoreResult  # the real result, with the Full picture parts filled in
    full_total: float
    what_if: ScoreResult | None  # same listing with a seller note, when it has none


def whole(x: float) -> str:
    """A score as a whole number, halves rounded up (the home page does the same)."""
    return str(Decimal(str(x)).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def build(cfg: Config) -> Sample:
    """Run the sample row through the pipeline."""
    listing = parse_row(1, SAMPLE_ROW)
    result = score_listing(listing, cfg)
    result.factors = factor_parts(listing, result.total, cfg)  # unrated factors count as cautious
    full = result.full_total
    what_if = None
    if not (result.metrics.seller_financing or 0):
        what_if = score_listing(replace(listing, seller_financing_pct=cfg.site.sample_seller_note_pct), cfg)
    return Sample(listing, result, full, what_if)


# ---------------------------------------------------------------- pieces

def _table(caption: str, head: list[str], rows: list[str], foot: str = "", words: tuple[int, ...] = ()) -> str:
    """A table with a caption, column headers and row headers, in a box that scrolls sideways on a phone."""
    cols = "".join(f'<th scope="col"{NUM if i > 0 and i not in words else ""}>{h}</th>' for i, h in enumerate(head))
    tfoot = f"<tfoot>{foot}</tfoot>" if foot else ""
    return (f'<div class="sx-wrap" tabindex="0" role="region" aria-label="{e(caption)}, scrolls sideways">'
            f'<table class="sx"><caption class="sx-cap">{e(caption)}</caption><thead><tr>{cols}</tr></thead>'
            f"<tbody>{''.join(rows)}</tbody>{tfoot}</table></div>")


def _row(name: str, *cells: str, why: str = "", words: tuple[int, ...] = ()) -> str:
    # words: positions (1 is the first cell after the row header) of columns that hold text, not figures
    sub = f'<span class="sx-why">{why}</span>' if why else ""
    tds = "".join(f'<td{"" if i in words else NUM}>{c}</td>' for i, c in enumerate(cells, 1))
    return f'<tr><th scope="row">{name}{sub}</th>{tds}</tr>'


def _inputs(s: Sample) -> str:
    l = s.listing
    pct = "none" if l.seller_financing_pct is None else f"{l.seller_financing_pct:.0%}"
    shown = (
        ("Business", "name", e(l.name)),
        ("Asking price", "asking_price", money(l.asking_price)),
        ("Yearly sales (revenue)", "revenue", money(l.revenue)),
        ("Owner's yearly earnings (SDE)", "sde", money(l.sde)),
        ("Industry", "industry", e(l.industry)),
        ("Years in business", "years_in_business", f"{l.years_in_business:g}"),
        ("Reason for sale", "reason_for_sale", e(l.reason_for_sale)),
        ("Seller financing", "seller_financing_pct", pct),
    )
    bad = {i.field for i in l.issues}
    rows = [_row(label, value, "Check it" if field in bad else "Present and readable", words=(1, 2))
            for label, field, value in shown]
    return _table("The listing's eight facts, as it states them", ["Fact", "Listing says", "Check"], rows,
                  words=(1, 2))


def _bank_rate_words(cfg: Config) -> str:
    lr = cfg.loan_rate
    if lr.mode == "fixed":
        return f"a fixed {lr.fixed_rate:.2%}"
    when = f", checked {e(lr.prime_checked)}" if lr.prime_checked else ""
    return f"prime ({lr.prime_rate:.2%}{when}) plus a spread that depends on the loan size"


def _metric_rows(m: Metrics, cfg: Config) -> list[str]:
    a, sn = cfg.assumptions, cfg.seller_note
    note = m.notes

    def how(key: str, formula: str) -> str:
        return f"n/a: {e(note[key])}" if key in note else formula

    rate = "n/a" if m.annual_rate is None else f"{m.annual_rate:.2%}"
    dscr_how = ("(cash flow for debt) ÷ (bank + seller note payments)" if sn.include_in_dscr
                else "(cash flow for debt) ÷ (bank payments)")
    cash = "n/a" if m.cash_return is None else f"{m.cash_return:.0%}"
    rows = [
        ("Price multiple", ratio(m.multiple, "×"), how("multiple", "asking price ÷ SDE"),
         "Years of the owner's earnings you pay for the business."),
        ("Price to sales", ratio(m.price_to_revenue), how("price_to_revenue", "asking price ÷ yearly sales"),
         "What you pay for each dollar of sales."),
        ("Replacement manager's pay", money(m.manager_salary), e(m.manager_salary_how),
         "A buyer who won't run it needs to pay someone who will. The rule is in the settings."),
        ("Cash flow for debt", money(m.cash_flow_for_debt), how("cash_flow_for_debt", "SDE − manager's pay"),
         "What is left to pay the loans."),
        ("Seller note", money(m.seller_financing), "seller financing % × asking price",
         "Part of the price the seller lends you."),
        ("Bank loan", money(m.loan), how("loan", f"asking price × (1 − {a.down_payment:.0%} down) − seller note"),
         "The rest of the price, borrowed from a bank."),
        ("Bank interest rate", rate, _bank_rate_words(cfg), "From the settings. Your lender's quote may differ."),
        ("Bank payment per month", money(m.monthly_payment),
         f"L × r ÷ (1 − (1 + r)^−n), with r = rate ÷ 12 and n = {a.term_years:g} years × 12",
         "L is the loan. This is the standard loan payment formula."),
        ("Bank payments per year", money(m.annual_debt_service), "monthly payment × 12", ""),
        ("Seller note payments per year", money(m.seller_annual_debt_service),
         f"{sn.annual_rate:.2%} over {sn.term_years:g} years, starting after {sn.standby_years:g} years on standby",
         "Worked out the same way as the bank loan."),
        ("Loan cover (DSCR)", ratio(m.dscr), how("dscr", dscr_how),
         "How many times the earnings cover the loan payments. Under "
         f"{a.dscr_threshold:g} is a red flag."),
        ("Loan cover, bank only", ratio(m.dscr_bank_only), "(cash flow for debt) ÷ (bank payments)",
         "The cover while the seller note is on standby."),
        ("Earnings cushion (SDE cushion)", stress_cell(m),
         how("sde_cushion", f"(SDE − break-even SDE) ÷ SDE, where break-even SDE = {a.dscr_threshold:g} × "
                            "debt payments + manager's pay"),
         "How far earnings can fall before the loan is no longer covered. Shown only; never scored."),
        ("Cash return per year", cash,
         how("cash_return", "(cash flow for debt − all loan payments) ÷ down payment"),
         "What you earn each year on the cash you put in, before taxes and other costs."),
    ]
    return [_row(name, value, formula, why=why, words=(2,)) for name, value, formula, why in rows]


def _metrics(s: Sample, cfg: Config) -> str:
    return _table("Every figure, with the formula behind it", ["Measure", "Value", "How it is worked out"],
                  _metric_rows(s.result.metrics, cfg), words=(2,))


def _stress(s: Sample, cfg: Config) -> str:
    m = s.result.metrics
    sentence = stress_sentence(m, cfg)
    if sentence is None:
        return ("<p>There is no earnings cushion to report for this listing, because its earnings or loan "
                "figures are missing.</p>")
    rows = [
        _row("Listed earnings (SDE)", money(s.listing.sde)),
        _row("Break-even earnings", money(m.breakeven_sde),
             why=f"The lowest earnings that still cover the loan payments {cfg.assumptions.dscr_threshold:g}×."),
        _row("Earnings cushion", stress_cell(m), why="How far earnings can fall before reaching break-even."),
    ]
    return (f'<p class="t-lead">{e(sentence)}</p>'
            + _table("Earnings stress test", ["Measure", "Amount"], rows)
            + '<p class="sx-note">Display only. The cushion never changes a score and is not a red flag.</p>')


def _what_if(s: Sample, cfg: Config) -> str:
    sn = cfg.seller_note
    intro = (f'<p>A seller note is a loan from the seller for part of the price. Banks usually want it left unpaid '
             f'for the first {sn.standby_years:g} years (a standby period), so during that time only the bank is '
             f'paid and the loan cover looks stronger. Then the note starts to be paid back, over '
             f'{sn.term_years:g} years at {sn.annual_rate:.2%}.</p>')
    base = s.result.metrics
    cols = [("As listed", base)]
    if s.what_if is None:
        lead = (f'<p>This listing includes a seller note, so the numbers below are the real ones.</p>')
    else:
        pct = cfg.site.sample_seller_note_pct
        lead = (f'<p>This made-up listing has no seller note, so both columns of loan cover are the same. '
                f'To show how a note changes the picture, the second column asks: what if the seller had '
                f'financed {pct:.0%} of the price? That column is an illustration, not part of the listing '
                f'or its scores.</p>')
        cols.append((f"If the seller financed {pct:.0%}", s.what_if.metrics))
    items = (
        ("Seller note", lambda m: money(m.seller_financing), ""),
        ("Bank loan", lambda m: money(m.loan), ""),
        ("Bank interest rate", lambda m: "n/a" if m.annual_rate is None else f"{m.annual_rate:.2%}",
         "A smaller loan can fall in a cheaper size band."),
        ("Bank payments per year", lambda m: money(m.annual_debt_service), ""),
        ("Seller note payments per year, after standby", lambda m: money(m.seller_annual_debt_service), ""),
        ("Loan cover while the note is on standby (bank only)", lambda m: ratio(m.dscr_bank_only), ""),
        ("Loan cover once the note is being paid (DSCR)", lambda m: ratio(m.dscr),
         "This is the figure the score uses." if sn.include_in_dscr else
         "The settings leave the note out of this figure."),
        ("Earnings cushion after standby", stress_cell, ""),
    )
    rows = [_row(name, *(f(m) for _, m in cols), why=why) for name, f, why in items]
    table = _table("Seller note standby, bank only against every payment", ["Measure", *[c for c, _ in cols]], rows)
    return intro + lead + table


def _score_rows(parts: list[ScorePart], cfg: Config, *, factor: bool) -> list[str]:
    rows = []
    for p in parts:
        if p.note == NOT_RATED:
            why = f"Unrated, counted as {cfg.factors.unrated_score:g}"
        elif factor and p.name == "On paper":
            why = "The listing's own numbers, from the table above"
        else:
            why = e(p.raw) + (f" ({e(p.note)})" if p.note and p.note != p.raw else "")
        rows.append(_row(e(PLAIN_NAMES.get(p.name, p.name)), f"{p.weight:.0%}", whole(p.score), whole(p.points),
                         why=why))
    return rows


def _scores(s: Sample, cfg: Config) -> str:
    r = s.result
    head = ["Part", "Weight", "Score (0 to 100)", "Points"]

    def foot(label: str, total: float) -> str:
        return f'<tr><th scope="row">{label}</th><td class="sx-n"></td><td class="sx-n"></td><td class="sx-n">{whole(total)}</td></tr>'

    paper = _table("On paper: the listing's own numbers", head, _score_rows(r.parts, cfg, factor=False),
                   foot("On paper", r.total))
    full = _table("Full picture: On paper plus how the business suits a hands-off, low-risk buyer", head,
                  _score_rows(r.factors, cfg, factor=True), foot("Full picture", s.full_total))
    return f"""<h3>On paper</h3>
      <p>Scores the listing on its own numbers. Each part gets 0 to 100, is multiplied by its weight, and the points add up to the total.</p>
      {paper}
      <h3>Full picture</h3>
      <p>Adds what matters if you won't run the business yourself: how hands-off it is, how risky, whether the sales will last and whether the claims hold up. Claude rates those only when you ask, and every rating cites a source. Until then each counts as a cautious {cfg.factors.unrated_score:g}, as here.</p>
      {full}
      <p class="sx-note">Scores are rounded to whole numbers. The weights are in the settings.</p>"""


def _glance(s: Sample, cfg: Config) -> str:
    favour, checking = glance(s.result, cfg)

    def block(title: str, mark: str, points, empty: str) -> str:
        items = "".join(f'<li><span class="sx-mark" aria-hidden="true">{mark}</span>{e(p.text)}</li>' for p in points)
        return f'<div><h3>{title}</h3><ul class="sx-list">{items or f"<li>{empty}</li>"}</ul></div>'

    return ('<div class="sx-two">'
            + block("Working in its favour", "✓", favour, "Nothing stands out yet.")
            + block("Worth checking", "!", checking, "Nothing found by screening. That does not mean there is nothing.")
            + "</div>")


def _flags(s: Sample) -> str:
    flags = s.result.red_flags
    if not flags:
        return ('<p class="sx-none">No red flags found by screening. That does not mean there are none: '
                "screening only sees the numbers the listing states.</p>")
    items = "".join(f'<li><span class="sx-mark sx-mark--red" aria-hidden="true">⚠</span>{e(f)}</li>' for f in flags)
    return f'<ul class="sx-list sx-list--flags">{items}</ul>'


def questions(s: Sample, cfg: Config) -> list[tuple[str, str]]:
    """What to ask the seller: (question, why it matters), built from this listing's own results."""
    r, l, m = s.result, s.listing, s.result.metrics
    out: list[tuple[str, str]] = []
    for flag in r.red_flags:
        out.append((f"Can you explain this, and show me the document that proves it? {flag}",
                    "Equanta raised it as a red flag."))
    out.append(("Which costs did you add back to reach the owner's earnings (SDE), and can I see the tax returns "
                "that match?",
                "SDE is the seller's own figure, and Equanta takes it as stated. Add-backs are where it gets stretched."))
    if m.sde_cushion is not None and m.sde_cushion < cfg.stress.good_at:
        out.append(("How have earnings moved year to year, and what would make them fall?",
                    "The earnings cushion is thin enough that a modest miss would leave the loan payments short."))
    if m.dscr is not None and m.dscr < cfg.assumptions.dscr_threshold or (
            m.sde_cushion is not None and m.sde_cushion < cfg.stress.concern_below):
        out.append(("Would you carry part of the price as a seller note with a standby period?",
                    "A note left unpaid for the first years lowers what the bank sees you paying."))
    if l.reason_for_sale:
        out.append((f"You say you're selling because: \"{l.reason_for_sale}\". When did you decide, and how long "
                    "will you stay to train me?",
                    "A reason that checks out, and a handover period, lower the risk of the sale."))
    for p in r.factors:
        if p.note == NOT_RATED and p.name in FACTOR_QUESTIONS:
            q, why = FACTOR_QUESTIONS[p.name]
            out.append((q, f"{why} ({p.name} is unrated here.)"))
    return out


def _questions(s: Sample, cfg: Config) -> str:
    items = "".join(f'<li><p class="sx-q">{e(q)}</p><p class="sx-why">{e(why)}</p></li>' for q, why in questions(s, cfg))
    return f'<ol class="sx-qs">{items}</ol>'


def _top(s: Sample, cfg: Config) -> str:
    r = s.result
    v = verdict(r, cfg)
    return f"""<p class="sx-badge">Made-up example</p>
      <h1 id="sample-h">A whole Equanta memo, on a business that doesn't exist.</h1>
      <p class="t-lead">This is what you get for every listing you screen. The business, its seller and its numbers are invented for this page. Nothing here is a real listing, and nothing is for sale.</p>
      <p>Every figure below is worked out by the same code that screens a real listing, using Equanta's default settings. Plain words come first, with the usual term in brackets.</p>
      <div class="sx-head">
        <p class="sx-name">{e(s.listing.label)}</p>
        <p class="sx-verdict">Verdict: <b>{e(v.label)}</b>, {e(v.meaning)}.</p>
        <p class="sx-scores"><span><b>{whole(s.full_total)}</b> Full picture</span><span><b>{whole(r.total)}</b> On paper</span></p>
        <p class="sx-note">{e(v.reason)}</p>
      </div>
      <blockquote class="sx-disc">{e(DISCLAIMER)}</blockquote>"""


def render(*, nonce: str, cfg: Config, contact: str, analytics: str = "") -> str:
    s = build(cfg)
    main = f"""<main id="top" class="doc doc--sample">
  <article class="doc__page" aria-labelledby="sample-h">
    <div class="wrap doc__wrap doc__wrap--wide">
      <p class="doc__back"><a class="link" href="/">Back to Equanta</a></p>
      {_top(s, cfg)}
      <h2>The listing's numbers</h2>
      <p>The eight facts Equanta reads from a listing. A missing or unclear one is flagged, never dropped.</p>
      {_inputs(s)}
      <h2>Every figure and its formula</h2>
      {_metrics(s, cfg)}
      <h2>Can the business cover the loan?</h2>
      {_stress(s, cfg)}
      <h2>If the seller carries part of the price</h2>
      {_what_if(s, cfg)}
      <h2>The score, part by part</h2>
      {_scores(s, cfg)}
      <h2>At a glance</h2>
      {_glance(s, cfg)}
      <h2>Red flags to verify</h2>
      {_flags(s)}
      <h2>What to ask the seller</h2>
      <p>Questions built from this listing's own results. Bring them to your first call.</p>
      {_questions(s, cfg)}
      <blockquote class="sx-disc">{e(DISCLAIMER)}</blockquote>
      <p class="doc__actions"><a class="btn btn--primary" href="/#access-hero">Join the early-access list</a><a class="btn btn--line" href="/">Back to Equanta</a></p>
    </div>
  </article>
</main>"""
    return document(nonce=nonce, title=TITLE, description=DESCRIPTION, og_title=TITLE,
                    og_description=DESCRIPTION, page="sample", main=main, foot=footer(contact=contact),
                    analytics=analytics)
