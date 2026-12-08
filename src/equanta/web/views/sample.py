"""The public sample memo: one made-up listing, worked through the real pipeline.

Open to everyone, no sign-in and no email. The listing is a made-up row (the same one as in
fixtures/sample_listings.csv, which a test checks), read by ingest.parse_row, scored by
scoring.score_listing and written up here. Nothing on the page is a typed-in result: every figure
comes from those functions and from the settings (config.toml), so the page cannot drift from what
the product shows. The red-flag and seller-note sections show only when the listing has something
to put in them. The row is the one the home-page hero scores, so the two pages agree.
"""

from dataclasses import dataclass, replace
from decimal import ROUND_HALF_UP, Decimal

from ...afford import AddBack
from ...afford_text import COLUMNS as AFFORD_COLUMNS, TITLE as AFFORD_TITLE, afford
from ...config import Config
from ...glance import glance, industry_sentence
from ...haircut import EXPLAIN as HAIRCUT_EXPLAIN, HEADING as HAIRCUT_HEADING, cells, haircut_table, headers
from ...ingest import parse_row
from ...models import Listing, Metrics, ScorePart, ScoreResult
from ...ratings import NOT_RATED
from ...report import DISCLAIMER, money, ratio
from ...scoring import CASH, DEBT, PRICE, factor_parts, score_listing
from ...stress import stress_cell, stress_sentence
from ...verdict import verdict
from .common import chrome, e
from .layout import STATEMENT, home_path
from .marketing import ACTION, FORM_NOTE, document, footer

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

# Made-up add-backs for the made-up listing, like the row above: what a seller's broker might count in the
# SDE. They add up to less than its SDE. The panel shows how a lender would sort them. Never real figures.
SAMPLE_ADDBACKS = (
    AddBack("Owner's salary and payroll tax", 95_000, "owner_salary"),
    AddBack("Owner's truck and phone", 14_000, "owner_benefits"),
    AddBack("Website rebuilt last year", 9_000, "one_time"),
    AddBack("Savings from hiring a dispatcher", 18_000, "pro_forma"),
)

PLAIN_NAMES = {  # the score's own part names, with the plain words first
    PRICE: "Price vs market (price ÷ yearly earnings)",
    CASH: "Cash return",
    DEBT: "Debt safety (loan cover, DSCR)",
}

LABELS = ("Weight", "Score", "Points")  # the score tables' figures, named when a row stacks
OF_100 = "/100"  # shown after each part's score so a bare number is never ambiguous
SCORE_MEANS = {
    "Full picture": "The On paper score plus how well the business suits a hands-off, low-risk buyer.",
    "On paper": "The listing's own numbers only: price, cash return, loan cover, red flags and missing facts.",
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


def whole(x: float) -> str:
    """A score as a whole number, halves rounded up (the home page does the same)."""
    return str(Decimal(str(x)).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def build(cfg: Config) -> Sample:
    """Run the sample row through the pipeline."""
    listing = parse_row(1, SAMPLE_ROW)
    result = score_listing(listing, cfg)
    result.factors = factor_parts(listing, result.total, cfg)  # unrated factors count as cautious
    full = result.full_total
    return Sample(listing, result, full)


# ---------------------------------------------------------------- pieces

def _table(caption: str, head: list[str], rows: list[str], foot: str = "", words: tuple[int, ...] = (),
           kind: str = "") -> str:
    """A table with a caption, column headers and row headers. On a phone each row stacks (see mk-site.css),
    so nothing scrolls sideways."""
    cols = "".join(f'<th scope="col"{NUM if i > 0 and i not in words else ""}>{h}</th>' for i, h in enumerate(head))
    tfoot = f"<tfoot>{foot}</tfoot>" if foot else ""
    label = e(f"{caption} table, scrolls sideways")
    return (f'<div class="sx-wrap" tabindex="0" role="region" aria-label="{label}">'
            f'<table class="sx{" sx--" + kind if kind else ""}"><caption class="sx-cap">{e(caption)}</caption>'
            f"<thead><tr>{cols}</tr></thead><tbody>{''.join(rows)}</tbody>{tfoot}</table></div>")


def _row(name: str, *cells: str, why: str = "", words: tuple[int, ...] = (), labels: tuple[str, ...] = ()) -> str:
    # words: positions (1 is the first cell after the row header) of columns that hold text, not figures
    # labels: a name for each cell, shown beside it when the row stacks on a phone
    sub = f'<span class="sx-why">{why}</span>' if why else ""
    tds = "".join(f'<td{"" if i in words else NUM}{f" data-label={chr(34)}{e(labels[i - 1])}{chr(34)}" if labels else ""}>{c}</td>'
                  for i, c in enumerate(cells, 1))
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
    rows = [_row(label, value, why="Check it" if field in bad else "", words=(1,))
            for label, field, value in shown]
    return _table("The listing's eight facts, as it states them", ["Fact", "Listing says"], rows, words=(1,),
                  kind="facts")


def _bank_rate_words(cfg: Config) -> str:
    lr = cfg.loan_rate
    if lr.mode == "fixed":
        return f"a fixed {lr.fixed_rate:.2%}"
    when = f", checked {e(lr.prime_checked)}" if lr.prime_checked else ""
    return f"the bank's base rate (prime), {lr.prime_rate:.2%}{when}, plus a spread that depends on the loan size"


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
         "How far earnings can fall before the loan is no longer covered. It sits beside the score."),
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
            + '<p class="sx-note">It sits beside the score.</p>')


def _haircut(s: Sample, cfg: Config) -> str:
    """The memo's 'If earnings are lower' table, from the same function the memo uses."""
    t = haircut_table(s.result, cfg)
    if not t.rows:
        return f"<p>n/a: {e(t.reason)}.</p>"
    head = headers(cfg)
    rows = [_row(e(c[0]), *(e(x) for x in c[1:]), labels=tuple(head[1:])) for c in map(cells, t.rows)]
    note = f'<p class="sx-note">{e(t.debt_note)}.</p>' if t.debt_note else ""
    return (f"<p>{e(HAIRCUT_EXPLAIN)}</p>" + _table("Earnings cut by each step", head, rows, kind="cuts") + note)


def _standby(s: Sample, cfg: Config) -> str:
    """The seller-note section, or "" when the listing has no seller note."""
    sn = cfg.seller_note
    m = s.result.metrics
    intro = (f'<p>A seller note is a loan from the seller for part of the price. Banks usually want it left unpaid '
             f'for the first {sn.standby_years:g} years (a standby period), so during that time only the bank is '
             f'paid and the loan cover looks stronger. Then the note starts to be paid back, over '
             f'{sn.term_years:g} years at {sn.annual_rate:.2%}.</p>')
    if not m.seller_financing:
        return ""
    items = (
        ("Seller note", money(m.seller_financing), ""),
        ("Bank loan", money(m.loan), ""),
        ("Bank payments per year", money(m.annual_debt_service), ""),
        ("Seller note payments per year, after standby", money(m.seller_annual_debt_service), ""),
        ("Loan cover while the note is on standby (bank only)", ratio(m.dscr_bank_only), ""),
        ("Loan cover once the note is being paid (DSCR)", ratio(m.dscr),
         "This is the figure the score uses." if sn.include_in_dscr else
         "The settings leave the note out of this figure."),
    )
    rows = [_row(name, value, why=why) for name, value, why in items]
    return intro + _table("Seller note standby, bank only against every payment", ["Measure", "As listed"], rows)


def _fit_words(p: ScorePart) -> str:
    """Industry fit in plain words (this page only; the app words it as the user's own view)."""
    name = p.raw if p.raw[1:] != p.raw[1:].lower() else p.raw[:1].lower() + p.raw[1:]  # keep HVAC as HVAC
    return f"Equanta's default view of {name}: {p.score:g} of 100"


def points(p: ScorePart, factor: bool) -> str:
    """Full picture points show two decimals, so the rows add up to the shown total."""
    return f"{p.points:.2f}" if factor else whole(p.points)


def _score_rows(parts: list[ScorePart], cfg: Config, *, factor: bool) -> list[str]:
    rows = []
    for p in parts:
        if p.note == NOT_RATED:
            why = f"Unrated, counted as {cfg.factors.unrated_score:g}"
        elif factor and p.name == "On paper":
            why = "The listing's own numbers, from the table above"
        elif p.name == "Industry fit" and p.raw and p.raw != "missing":
            why = e(_fit_words(p))
        else:
            why = e(p.raw) + (f" ({e(p.note)})" if p.note and p.note != p.raw else "")
        rows.append(_row(e(PLAIN_NAMES.get(p.name, p.name)), f"{p.weight:.0%}", whole(p.score) + OF_100, points(p, factor),
                         why=why, labels=LABELS))
    return rows


def _scores(s: Sample, cfg: Config) -> str:
    r = s.result
    head = ["Part", "Weight", "Score", "Points"]

    def foot(label: str, shown: str) -> str:
        return (f'<tr><th scope="row">{label}</th><td class="sx-n"></td><td class="sx-n"></td>'
                f'<td class="sx-n" data-label="Points">{shown}</td></tr>')

    paper = _table("On paper: the listing's own numbers", head, _score_rows(r.parts, cfg, factor=False),
                   foot("On paper", whole(r.total)), kind="parts")
    full = _table("Full picture: On paper plus how the business suits a hands-off, low-risk buyer", head,
                  _score_rows(r.factors, cfg, factor=True), foot("Full picture", f"{s.full_total:.2f}"), kind="parts")
    return f"""<h3>On paper</h3>
      <p>Scores the listing on its own numbers. Each part gets 0 to 100, is multiplied by its weight, and the points add up to the total.</p>
      {paper}
      <h3>Full picture</h3>
      <p>Adds what matters if you won't run the business yourself: how hands-off it is, how risky, whether the sales will last and whether the claims hold up. Claude rates these on request, and every rating cites a source. Until then each counts as a cautious {cfg.factors.unrated_score:g}, as here.</p>
      {full}
      <p class="sx-note">Scores are rounded to whole numbers; the Full picture points show two decimals so the rows add up. The weights are in the settings.</p>"""


def _glance(s: Sample, cfg: Config) -> str:
    favour, checking = glance(s.result, cfg)
    fit = next((p for p in s.result.factors if p.name == "Industry fit" and p.raw), None)

    def words(text: str) -> str:
        return _fit_words(fit) + "." if fit and text == industry_sentence(fit) else text

    def block(title: str, mark: str, points, empty: str) -> str:
        items = "".join(f'<li><span class="sx-mark" aria-hidden="true">{mark}</span>{e(words(p.text))}</li>' for p in points)
        return f'<div><h3>{title}</h3><ul class="sx-list">{items or f"<li>{empty}</li>"}</ul></div>'

    return ('<div class="sx-two">'
            + block("Working in its favour", "✓", favour, "Nothing stands out yet.")
            + block("Worth checking", "!", checking, "Nothing found by screening. That does not mean there is nothing.")
            + "</div>")


def _flags(s: Sample) -> str:
    """The red-flag list, or "" when screening found none."""
    flags = s.result.red_flags
    if not flags:
        return ""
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
            out.append((q, why))
    return out


def _questions(s: Sample, cfg: Config) -> str:
    items = "".join(f'<li><p class="sx-q">{e(q)}</p><p class="sx-why">{e(why)}</p></li>' for q, why in questions(s, cfg))
    return f'<ol class="sx-qs">{items}</ol>'


def _top(s: Sample, cfg: Config) -> str:
    r = s.result
    v = verdict(r, cfg)

    def score(name: str, total: float) -> str:
        return (f'<div class="sx-score"><p class="sx-score__n"><b>{whole(total)}</b> out of 100</p>'
                f'<p class="sx-score__k">{name}</p><p class="sx-note">{SCORE_MEANS[name]}</p></div>')

    return f"""<div class="sx-top">
      <p class="sx-badge">Made-up example</p>
      <h1 id="sample-h">See a full Equanta memo, start to finish.</h1>
      <p class="t-lead">This is what you get for every listing you screen. The business, seller and numbers are made up for this page.</p>
      <p class="sx-intro">Every figure below is worked out by the same calculations Equanta runs on a real listing, using Equanta's default settings. Plain words come first, with the usual term in brackets.</p>
      <div class="sx-head">
        <p class="sx-name">{e(s.listing.label)}</p>
        <p class="sx-verdict">Verdict: <b>{e(v.label)}</b>, {e(v.meaning)}.</p>
        <p class="sx-note">Your first read on whether it deserves a call. {e(v.reason)}</p>
        <div class="sx-scores">{score("On paper", r.total)}{score("Full picture", s.full_total)}</div>
      </div>
      {_cta('<p class="doc__actions sx-cta"><a class="btn btn--primary" href="/#access-hero">' + ACTION + '</a></p>')}
      <p class="sx-note sx-ask">{STATEMENT} {e(FORM_NOTE)} <a class="link" href="/privacy">Privacy</a></p>
      <blockquote class="sx-disc">{e(DISCLAIMER)}</blockquote>
    </div>"""


def _afford(s: Sample, cfg: Config) -> str:
    """The "Can you afford it?" panel on the sample add-backs. No cash: this page is public."""
    # only the limits, the lender view and the add-backs of this run are used; the scores above stay as they are
    r = score_listing(replace(s.listing, addbacks=list(SAMPLE_ADDBACKS)), cfg)
    a = afford(r, cfg)
    out = [f"<p>{e(a.lede)}</p>", f'<p class="t-lead">{e(a.headline)}</p>']
    out += [f"<p>{e(x)}</p>" for x in (a.caution, a.limited, a.assumes, a.ask) if x]
    out.append("<ul>" + "".join(f"<li>{e(n)}</li>" for n in a.notes) + "</ul>")
    rows = [_row(e(x.label), e(x.amount), e(x.treatment), e(x.proof), words=(2, 3), labels=AFFORD_COLUMNS[1:])
            for x in a.rows]
    out.append(_table("Add-backs, as lenders usually treat them", [e(c) for c in AFFORD_COLUMNS], rows, words=(2, 3),
                      kind="addbacks"))
    out += [f'<p class="sx-total"><strong>{e(a.totals)}</strong></p>', f'<p class="sx-note">{e(a.owner_note)}</p>',
            f'<p class="sx-note">{e(a.footer)}</p>']
    return "".join(out)


def _cta(button: str) -> str:
    """The early-access button, for visitors who are not signed in (signed in, its address would only
    redirect to the dashboard, where the sign-up form is not drawn)."""
    return "" if chrome().account else button


def section(title: str, body: str) -> str:
    """A heading and its body, or nothing when the body is empty."""
    return f"<h2>{e(title)}</h2>\n      {body}" if body else ""


def render(*, nonce: str, cfg: Config, contact: str, analytics: str = "") -> str:
    s = build(cfg)
    main = f"""<main id="top" class="doc doc--sample">
  <article class="doc__page" aria-labelledby="sample-h">
    <div class="wrap doc__wrap doc__wrap--wide">
      <p class="doc__back"><a class="link" href="{home_path()}">Back to Equanta</a></p>
      {_top(s, cfg)}
      <h2>The listing's numbers</h2>
      <p>The eight facts Equanta reads from a listing. A missing or unclear one is flagged, never dropped.</p>
      {_inputs(s)}
      <h2>Every figure and its formula</h2>
      {_metrics(s, cfg)}
      <h2>Can the business cover the loan?</h2>
      {_stress(s, cfg)}
      <h2>{e(HAIRCUT_HEADING)}</h2>
      {_haircut(s, cfg)}
      {section("Seller note and bank-only cover", _standby(s, cfg))}
      <h2>{e(AFFORD_TITLE)}</h2>
      {_afford(s, cfg)}
      <h2>The score, part by part</h2>
      {_scores(s, cfg)}
      <h2>At a glance</h2>
      {_glance(s, cfg)}
      {section("Red flags to verify", _flags(s))}
      <h2>What to ask the seller</h2>
      <p>Questions built from this listing's own results. Bring them to your first call.</p>
      {_questions(s, cfg)}
      <blockquote class="sx-disc">{e(DISCLAIMER)}</blockquote>
      <p class="doc__actions">{_cta('<a class="btn btn--primary" href="/#access-hero">' + ACTION + '</a>')}<a class="btn btn--line" href="{home_path()}">Back to Equanta</a></p>
    </div>
  </article>
</main>"""
    return document(nonce=nonce, title=TITLE, description=DESCRIPTION, og_title=TITLE,
                    og_description=DESCRIPTION, page="sample", main=main, foot=footer(contact=contact),
                    analytics=analytics)
