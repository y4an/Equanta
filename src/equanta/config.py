"""Load and check config.toml. Every tunable number comes from here."""

import datetime
import math
import re
import tomllib
import urllib.parse
from dataclasses import dataclass, replace
from pathlib import Path

from .web.views.seo import DISALLOWED  # plain strings; the web package is not loaded by this import


class ConfigError(ValueError):
    """Bad or missing config value."""


@dataclass(frozen=True)
class Assumptions:
    down_payment: float
    term_years: int
    dscr_threshold: float


@dataclass(frozen=True)
class RateTier:
    up_to: float  # loan size limit for this tier (inf for the last)
    spread: float  # added to prime


@dataclass(frozen=True)
class LoanRate:
    mode: str  # "prime_plus" or "fixed"
    fixed_rate: float
    prime_rate: float
    tiers: tuple[RateTier, ...]
    prime_checked: str | None = None  # date prime was last verified


@dataclass(frozen=True)
class SellerNote:
    annual_rate: float
    term_years: int
    standby_years: float
    include_in_dscr: bool


@dataclass(frozen=True)
class ManagerSalary:
    mode: str  # "scaled" or "fixed"
    fixed: float
    pct_of_revenue: float
    min: float
    max: float


@dataclass(frozen=True)
class Weights:
    multiple: float
    cash_return: float
    dscr: float
    industry: float
    risk: float
    completeness: float


@dataclass(frozen=True)
class ScoringSettings:
    multiple_best: float
    multiple_worst: float
    benchmark_best_ratio: float
    benchmark_worst_ratio: float
    dscr_best: float
    dscr_worst: float
    cash_return_best: float
    cash_return_worst: float
    risk_flag_penalty: float
    sde_revenue_max: float
    margin_flag_ratio: float
    min_years: float
    industry_default: float
    suspect_sde_cap: float


@dataclass(frozen=True)
class Sanity:
    min_multiple: float
    max_multiple: float
    max_price_to_revenue: float
    max_years: float
    min_established_year: int
    max_scaled_amount: float  # an outside figure scaled by thousands, millions or billions may not exceed this


MULTIPLE_BASES = ("median", "average")


@dataclass(frozen=True)
class Industry:
    fit: float
    multiple_median: float | None = None  # the typical multiple; multiple_basis says if it is a median or an average
    multiple_basis: str = "median"
    sde_margin_typical: float | None = None


@dataclass(frozen=True)
class ResearchLimits:
    """Limits on research Claude saves for a listing."""

    finding_max_chars: int
    max_findings: int
    max_sources_per_finding: int
    source_title_max_chars: int
    max_researchers: int
    url_max_chars: int  # one source link


@dataclass(frozen=True)
class DossierLimits:
    """Limits on the buyer's dossier Claude saves for a listing. Display only."""

    point_max_chars: int  # one point
    line_max_chars: int  # a verdict line, a "what it means" line, a point's working
    cell_max_chars: int  # a table cell, column name or title
    max_points_per_section: int
    max_rows_per_table: int
    max_columns: int  # per table
    max_tables: int
    max_deciders: int
    max_meaning_lines: int  # per section
    max_total_chars: int  # all the text and links in one dossier
    url_max_chars: int  # one source link
    year_first: int  # a plain year in a question or gap (no label needed) is from this year ...
    year_last: int  # ... to this one
    law_number_max_digits: int  # the number in a law or rule name ("Prop 65") has at most this many digits
    point_words: int  # words of a point an error message quotes
    year_lead_words: tuple  # lower-case words a plain year may follow ("in 2024"); a month name also works
    follow_words: tuple  # the only lower-case words that may follow a plain year or a law number
    law_words: tuple  # capitalised words that make the number after them a law or rule number


class Written(float):
    """A decimal that remembers how config.toml wrote it, so a rate shows as 1.0820, not 1.082."""

    def __new__(cls, text: str):
        obj = super().__new__(cls, text)
        obj.text = text
        return obj


def rate_text(rate) -> str:
    """A rate as config writes it; a number built some other way is shown as Python prints it."""
    return getattr(rate, "text", None) or repr(rate)


FX_QUOTES = ("usd_per_unit", "per_usd")  # which way the source prints a currency's rate


@dataclass(frozen=True)
class FxCurrency:
    """One currency's published rates, kept exactly as the source prints them."""

    quote: str  # "usd_per_unit" (EUR 1.0820) or "per_usd" (CAD 1.3699)
    source: str  # e.g. "Fed G.5A", or the bank behind a peg (a peg may leave it blank)
    years: dict  # calendar year -> year-average rate as quoted
    peg: float | None = None  # a fixed official rate, valid for any year (not an average)

    def rate(self, year: int) -> float | None:
        """The rate as quoted for that year, or None if there is none."""
        return self.peg if self.peg is not None else self.years.get(year)

    def usd_per_unit(self, quoted: float) -> float:
        return quoted if self.quote == "usd_per_unit" else 1 / quoted


@dataclass(frozen=True)
class FxSettings:
    """Exchange rates for figures stated in another currency, by currency code."""

    currencies: dict  # code -> FxCurrency
    prior_year_until_month: int  # as_of may name the year before only from a full date up to this month


@dataclass(frozen=True)
class OutsideSettings:
    """Figures found outside the listing: how much each kind counts, and the limits on saving them."""

    weight_reported: float  # a filing or the company's own statement
    weight_derived: float  # simple arithmetic on reported figures
    weight_estimate: float  # a third-party database or analyst
    weight_benchmark: float  # an industry average
    estimate_cap: float  # both scores stop here when price, revenue or SDE rests on an estimate or benchmark
    stale_years: float  # a figure older than this counts one kind lower
    max_figures: int  # saved figures per listing
    title_max_chars: int  # a figure's source title
    chip_title_max_chars: int  # the source title shown in a portfolio row chip
    note_max_chars: int  # a derived figure's arithmetic
    url_max_chars: int  # a figure's source link
    fx: FxSettings | None = None  # from [fx], not from the [outside] table

    def weight(self, kind: str) -> float:
        return getattr(self, f"weight_{kind}")


@dataclass(frozen=True)
class CompaniesHouseSettings:
    """The UK Companies House lookup: hosts, limits and the tag names that mean turnover and profit."""

    api_host: str
    document_host: str
    redirect_hosts: tuple[str, ...]  # hosts the Document API may redirect to; the key is never sent there
    source_host_suffix: str  # a filed-document link on this host and path is in pounds
    source_path_marker: str
    document_link: str  # public page of a filed document, with {number} and {transaction}
    timeout_seconds: float
    max_redirects: int
    rate_limit_requests: int
    rate_limit_window_seconds: float
    max_requests_per_lookup: int
    max_json_bytes: int
    max_document_bytes: int
    max_facts: int
    filing_items: int
    search_items: int
    text_max_chars: int
    turnover_tags: tuple[str, ...]
    profit_tags: tuple[str, ...]
    assets_tags: tuple[str, ...]
    period_end_tags: tuple[str, ...]
    period_start_tags: tuple[str, ...]
    accounts_types: tuple[str, ...]  # filing-history type codes that are accounts
    allowed_scales: tuple[int, ...]  # iXBRL scale powers of ten a saved turnover may carry
    annual_days_min: int  # a saved turnover covers about a year: fewest days
    annual_days_max: int  # and most days
    source_title: str  # name saved with a filed figure, with {number}


@dataclass(frozen=True)
class Factors:
    """Full picture: On paper plus rated buyer factors."""

    paper: float
    hands_off: float
    risk_exposure: float
    durability: float
    claims: float
    industry_fit: float
    unrated_score: float  # score for a factor nobody has rated yet
    reason_max_chars: int

    @property
    def weights(self) -> dict[str, float]:
        return {k: getattr(self, k) for k in FACTOR_WEIGHTS}


@dataclass(frozen=True)
class GlanceSettings:
    """Which parts make the At a glance lists."""

    good_at: float  # a sub-score at or above this is in the listing's favour
    concern_at: float  # at or below this is worth checking
    max_points: int  # per list


@dataclass(frozen=True)
class StressSettings:
    """Earnings stress test: how far SDE can fall. Display only."""

    concern_below: float  # a cushion under this fraction is worth checking
    good_at: float  # at or above this fraction is in the listing's favour
    haircuts: tuple[float, ...]  # "If earnings are lower": SDE cut by each of these fractions
    what_if_cut: float  # the one cut the front page quotes (it uses the haircut nearest this)


@dataclass(frozen=True)
class _StressCutoffs:
    concern_below: float
    good_at: float
    what_if_cut: float


@dataclass(frozen=True)
class SbaSettings:
    """SBA 7(a) rules shown as notes. Display only; nothing here changes a score."""

    sop: str  # which SBA rulebook edition, e.g. "50 10 8.1"
    effective: datetime.date  # when that edition took effect
    min_equity_injection: float  # least cash the buyer puts in, share of project cost
    min_dscr: float  # least historical debt coverage for buying a business
    qoe_price_threshold: float  # price at or above which a quality of earnings report is required
    appraisal_price_threshold: float  # price above which an independent valuation is required
    max_term_years_business: float  # longest loan term for the business part of a purchase
    seller_consultant_max_months: int  # longest the seller may consult after the sale
    max_loan: float  # biggest Standard 7(a) loan
    max_limited_equity_share: float  # most of the equity injection a limited source (seller note) may cover
    lender_match_url: str  # SBA's free Lender Match page, linked under the SBA notes


HOURS_IN_WEEK = 168  # a week has this many hours; the owner-hours setting may not exceed it


@dataclass(frozen=True)
class DiligenceSettings:
    """Settings for the Diligence to plan for section. Display only; nothing here changes a score."""

    lease_cover_ratio: float  # warn when the lease has fewer years left than loan term x this
    owner_hours_min: float  # warn when the owner works at least this many hours a week


ADDBACK_TREATMENTS = ("accepted", "needs_proof", "rejected")  # how lenders usually treat an add-back


@dataclass(frozen=True)
class AddbackCategory:
    key: str
    label: str  # shown to the buyer
    treatment: str  # one of ADDBACK_TREATMENTS
    proof: str  # what a lender asks to see ("" when accepted without proof)
    source: str  # a link, or ASSUMPTION


@dataclass(frozen=True)
class AffordSettings:
    """Limits of the "Can you afford it?" panel (not lending rules)."""

    price_step: float  # prices and cash limits round down to a multiple of this
    max_cash: float  # most cash a buyer may enter


@dataclass(frozen=True)
class CriteriaSettings:
    """Limits on the buyer's saved wishes ("What you're looking for")."""

    max_amount: float  # most a price or cash flow wish may be
    max_hours: float  # most owner hours a week a wish may be
    max_industries: int  # most industries a wish may list
    industry_max_chars: int  # longest industry name in a wish


@dataclass(frozen=True)
class AddbackSettings:
    """Add-backs a buyer may enter against a listing's SDE. Display and the lender view only."""

    categories: dict[str, AddbackCategory]
    max_rows: int  # most rows on one listing
    max_label_chars: int  # longest label on one row
    form_blank_rows: int  # empty rows the web form shows beyond the saved ones


@dataclass(frozen=True)
class PipelineSettings:
    """The deal pipeline: next action, due date and stage history on a saved listing."""

    next_action_max_chars: int  # longest next action text
    status_history_max: int  # most stage changes kept per listing
    due_min_year: int  # earliest year a due date may have
    due_max_year: int  # latest year a due date may have
    due_soon_days: int  # the dashboard lists next steps due within this many days


@dataclass(frozen=True)
class QueueSettings:
    """Pages saved in the portfolio for Claude to screen later (Send to Equanta)."""

    items_max: int  # most pages waiting at once
    text_max_chars: int  # most characters of page text kept per page
    title_max_chars: int  # longest page title kept
    url_max_chars: int  # longest page link accepted
    body_max_bytes: int  # biggest request body POST /api/queue accepts


@dataclass(frozen=True)
class DigestSettings:
    """The weekly email to an account owner about their own portfolio."""

    window_days: int  # a change this many days back or fewer is "this week"
    max_lines: int  # most lines per section
    text_max_chars: int  # longest listing name or next step shown in a line
    max_per_run: int  # most emails one run sends
    send_timeout_seconds: int  # wait for the mail provider, per email
    idempotency_max_chars: int  # longest Idempotency-Key the mail provider accepts
    from_address: str  # the sender
    api_url: str  # the mail provider's send endpoint


@dataclass(frozen=True)
class OutreachSettings:
    """The broker outreach kit: first message and call script limits."""

    message_asks: int  # most "points I'd like to understand" in the first message
    script_max: int  # most questions in the call script
    follow_up_days: int  # Mark as Contacted: the follow-up is due this many days later
    mailto_max_chars: int  # longest mailto link; a longer one is left out


@dataclass(frozen=True)
class VerdictSettings:
    """Score cut-offs for the action verdict."""

    move_at: float  # Strong on paper needs at least this score
    call_at: float  # Worth a call
    watch_at: float  # Keep watching; below this is Likely a pass
    min_rated_to_rush: int  # factors a saved listing needs rated for Strong on paper
    max_sources: int  # source links shown next to the verdict label


FACTOR_WEIGHTS = ("paper", "hands_off", "risk_exposure", "durability", "claims", "industry_fit")


@dataclass(frozen=True)
class Config:
    assumptions: Assumptions
    loan_rate: LoanRate
    seller_note: SellerNote
    manager_salary: ManagerSalary
    weights: Weights
    scoring: ScoringSettings
    sanity: Sanity
    industries: dict[str, Industry]
    portfolio_dir: str  # where saved listings and their reports live
    note_max_chars: int  # longest note you can keep on a listing
    research: ResearchLimits
    factors: Factors
    glance: GlanceSettings
    verdict: VerdictSettings
    app: "AppSettings"
    recent_days: int  # how long a New or changed badge stays on a listing
    stress: StressSettings
    online: "OnlineSettings"
    site: "SiteSettings"
    usage: "UsageSettings"
    sba: SbaSettings
    export: "ExportSettings"
    chart: "ChartSettings"
    outside: OutsideSettings
    dossier: DossierLimits
    companies_house: CompaniesHouseSettings
    plans: "PlansSettings"
    addbacks: AddbackSettings
    afford: AffordSettings
    criteria: CriteriaSettings
    pipeline: PipelineSettings
    queue: QueueSettings
    outreach: OutreachSettings
    diligence: DiligenceSettings
    digest: DigestSettings


EXPORT_MAX_DECIMALS = 6  # the most decimals the export may keep (the owner's range is 0 to 6)


@dataclass(frozen=True)
class ExportSettings:
    """CSV export. Display only: rounding of the scores and ratios, never of money."""

    score_decimals: int
    ratio_decimals: int


@dataclass(frozen=True)
class ChartSettings:
    """The Portfolio score chart. Display only."""

    visible_rows: int  # rows shown before "Show all"
    zoom_pad: float  # points added each side when the axis zooms to the scores
    min_span: float  # narrowest axis, in points
    tick_target: int  # most labelled ticks on the axis


@dataclass(frozen=True)
class UsageSettings:
    """Site-wide daily counters (never per person) and the owner's Usage page."""

    keep_months: int  # whole months of counts kept; older rows are deleted
    recent_days: int  # days in the Usage page's daily table
    timeout_seconds: int  # wait for one counter database call


@dataclass(frozen=True)
class SiteSettings:
    """The hosted pages: cookies, form size, key limits, the preview port."""

    cookie_max_age_seconds: int  # longest a kept sign-in lasts, from sign-in (a refresh never extends it)
    signin_idle_seconds: int  # a kept sign-in ends after this long with no visit
    signin_session_cap_seconds: int  # longest an unticked sign-in lasts on the server, from sign-in
    google_verifier_seconds: int  # how long the Google sign-in proof cookie lives
    static_cache_seconds: int  # how long a browser may keep the stylesheet and script
    static_immutable_seconds: int  # how long it may keep a file fetched by its versioned address (?v=hash)
    preview_port: int  # port for the local preview
    form_max_bytes: int  # biggest form post accepted
    key_label_max_chars: int  # longest label on a personal key
    keys_max: int  # most personal keys one user can hold
    form_max_fields: int  # most fields a form or query string may carry
    signin_max_failures: int  # wrong tries per email-and-address pair, and per address, before a lockout
    signin_max_failures_per_email: int  # wrong tries per email from all addresses before a lockout
    signin_lockout_seconds: int  # how long a lockout lasts
    signin_max_tracked: int  # most sign-in counters kept in memory
    signin_email_max_chars: int  # longest email accepted at sign-in
    trusted_proxy_hops: int  # proxies adding to X-Forwarded-For; 0 uses the connection address
    trusted_proxy_hops_vercel: int  # the same, when the site runs on Vercel
    allow_check_seconds: int  # how long a key owner's allow-list check is kept
    auth_max_per_window: int  # sign-in or key checks per address in one window
    auth_window_seconds: int  # that window
    token_max_chars: int  # longest cookie or key that is looked at
    preview_session_seconds: int  # how long a local preview sign-in lasts
    live_retry_seconds: int  # wait before the live site tries again after a failed build
    retry_after_seconds: int  # Retry-After on a 502 or 503 reply: how long a client waits before trying again
    security_txt_days: int  # days ahead the security.txt Expires date is set
    secret_min_bytes: int  # shortest signing secret the live site accepts, after decoding
    google_origin: str  # where Supabase sends the browser for Google sign-in
    early_access_max_per_window: int  # early-access requests per address, and per email, in one window
    early_access_max_per_window_total: int  # early-access requests from everyone together in one window
    early_access_max_rows: int  # most emails the early-access list holds
    early_access_local_max_chars: int  # longest part before the @ on the early-access form
    ipv6_prefix_bits: int  # leading bits that count as one IPv6 visitor
    early_access_window_seconds: int  # that window
    early_access_email_max_chars: int  # longest email accepted on the early-access form
    early_access_page_rows: int  # rows asked for per call when the early-access list is downloaded
    contact_email: str  # where the privacy page says to write
    postal_address: str  # physical address in every email footer; blank means nothing can be sent
    unsubscribe_max_per_window: int  # unsubscribe page views (not opt-out POSTs) per address in one window
    unsubscribe_window_seconds: int  # that window
    signin_next_seconds: int  # how long the page wanted before sign-in is remembered
    next_path_max_chars: int  # longest page address remembered for that
    analytics_enabled: bool  # Vercel Web Analytics on the public pages
    analytics_script_path: str  # the same-origin path of its script; needed when enabled
    base_url: str  # the site's public https address (canonical links, share card, sitemap)
    theme_color: str  # browser bar and install colour, #rrggbb
    background_color: str  # install splash colour, #rrggbb
    discovery_cache_seconds: int  # how long robots.txt, sitemap.xml, the manifest and icons may be cached
    sitemap_paths: tuple[str, ...]  # public pages listed in sitemap.xml
    hsts_max_age_seconds: int  # how long browsers insist on https
    permissions_denied: tuple[str, ...]  # browser features switched off by Permissions-Policy


@dataclass(frozen=True)
class Plan:
    """One paid plan as the Pricing page words it. Display only: nothing here charges anyone."""

    name: str
    monthly: float  # dollars a month on the monthly plan
    yearly: float  # dollars a year on the yearly plan
    checks: int  # listings checked each month
    deep_dives: int  # deep-dive reports each month
    ratings: int  # listings rated each month


@dataclass(frozen=True)
class PlansSettings:
    """The plans, the free week and the notice, as the front page and Pricing page word them. Display only."""

    trial_days: int  # days free before the first charge
    reminder_days: int  # we email at least this many days before the first charge
    charge_report_days: int  # days after a charge in which a mistaken charge can be reported
    example_listings: int  # the worked example's listings checked...
    example_months: int  # ...over this many months
    gold: Plan
    diamond: Plan


@dataclass(frozen=True)
class OnlineSettings:
    """The hosted version: field reader, request size and monthly cap."""

    reader_model: str  # model that reads listing text into fields
    reader_max_tokens: int  # most tokens the reader may write back
    reader_timeout_seconds: int  # wait for one field-reader call
    reader_max_retries: int  # times a failed field-reader call is retried
    page_text_max_chars: int  # longest page text accepted
    max_body_bytes: int  # biggest request body the web API accepts
    import_max_bytes: int  # biggest request body /api/import accepts
    monthly_screens_max: int  # screens one user can run per month
    db_timeout_seconds: int  # wait for one database call
    auth_timeout_seconds: int  # wait for one sign-in call
    auth_max_response_bytes: int  # biggest sign-in reply read
    shortlist_size: int  # businesses on the dashboard's shortlist
    lead_names_max: int  # most names in one line of Home's lead
    name_max_chars: int  # longest listing name on the dashboard before it is cut in the middle
    client_timeout_seconds: int  # wait for one API call from the Mac
    login_wait_seconds: int  # how long `equanta login` waits for the approval


@dataclass(frozen=True)
class AppSettings:
    confirm_seconds: int  # wait before the "Yes, remove" button works
    max_body_bytes: int  # biggest request body the local page server accepts
    request_timeout_seconds: int  # a stalled connection is dropped after this long


def _is_number(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _table(data: dict, name: str) -> dict:
    table = data.get(name)
    if not isinstance(table, dict):
        raise ConfigError(f"missing [{name}] section")
    return table


def _section(data: dict, name: str, cls, text: tuple = (), flags: tuple = (), skip: tuple = ()):
    # Build one dataclass from one TOML table; every field is required (except those in skip).
    table = _table(data, name)
    values = {}
    for field in cls.__dataclass_fields__:
        if field in skip:
            continue
        if field not in table:
            raise ConfigError(f"missing {name}.{field}")
        v = table[field]
        if field in text:
            ok = isinstance(v, str)
            kind = "text"
        elif field in flags:
            ok = isinstance(v, bool)
            kind = "true or false"
        else:
            ok = _is_number(v)
            kind = "a number"
        if not ok:
            raise ConfigError(f"{name}.{field} must be {kind}, got {v!r}")
        values[field] = v
    return cls(**values)


def _choice(name: str, value: str, options: tuple[str, ...]) -> None:
    if value not in options:
        raise ConfigError(f"{name} must be one of {', '.join(options)}; got {value!r}")


def _loan_rate(data: dict) -> LoanRate:
    t = _table(data, "loan_rate")
    for key in ("mode", "fixed_rate", "prime_rate"):
        if key not in t:
            raise ConfigError(f"missing loan_rate.{key}")
    _choice("loan_rate.mode", t["mode"], ("prime_plus", "fixed"))
    for key in ("fixed_rate", "prime_rate"):
        if not _is_number(t[key]) or t[key] < 0:
            raise ConfigError(f"loan_rate.{key} must be a number >= 0")
    tiers = []
    for i, tier in enumerate(t.get("tiers", [])):
        if not (_is_number(tier.get("up_to")) and _is_number(tier.get("spread"))):
            raise ConfigError(f"loan_rate.tiers[{i}] needs numeric up_to and spread")
        tiers.append(RateTier(float(tier["up_to"]), float(tier["spread"])))
    if t["mode"] == "prime_plus":
        if not tiers:
            raise ConfigError("loan_rate.mode = prime_plus needs [[loan_rate.tiers]]")
        if [x.up_to for x in tiers] != sorted(x.up_to for x in tiers):
            raise ConfigError("loan_rate.tiers must be in order of up_to")
        if not math.isinf(tiers[-1].up_to):
            raise ConfigError("last loan_rate tier needs up_to = inf")
    # optional: a TOML date (2026-11-26) or a string
    checked = t.get("prime_checked")
    if checked is not None:
        if not isinstance(checked, (str, datetime.date)) or isinstance(checked, datetime.datetime):
            raise ConfigError("loan_rate.prime_checked must be a date like 2026-11-26")
        checked = str(checked).strip() or None
        if checked:
            try:
                datetime.date.fromisoformat(checked)
            except ValueError:
                raise ConfigError("loan_rate.prime_checked must be a date like 2026-11-26") from None
    return LoanRate(t["mode"], t["fixed_rate"], t["prime_rate"], tuple(tiers), checked)


def _industries(data: dict) -> dict[str, Industry]:
    table = data.get("industries", {})
    if not isinstance(table, dict):
        raise ConfigError("[industries] must be a table")
    out = {}
    for key, entry in table.items():
        where = f"industries.{key}"
        if not isinstance(entry, dict) or "fit" not in entry:
            raise ConfigError(f"{where} needs a fit score")
        for field, v in entry.items():
            if field not in Industry.__dataclass_fields__:
                raise ConfigError(f"{where}.{field} is not a known setting")
            if field != "multiple_basis" and not _is_number(v):
                raise ConfigError(f"{where}.{field} must be a number")
        # a typical multiple must say whether it is a median or an average, and the basis needs a multiple
        if "multiple_median" in entry and "multiple_basis" not in entry:
            raise ConfigError(f"{where}.multiple_basis is needed with multiple_median (\"median\" or \"average\")")
        if "multiple_basis" in entry and "multiple_median" not in entry:
            raise ConfigError(f"{where}.multiple_basis needs a multiple_median")
        if "multiple_basis" in entry and entry["multiple_basis"] not in MULTIPLE_BASES:
            raise ConfigError(f"{where}.multiple_basis must be \"median\" or \"average\"")
        if not 0 <= entry["fit"] <= 100:
            raise ConfigError(f"{where}.fit must be 0-100")
        if entry.get("multiple_median", 1) <= 0:
            raise ConfigError(f"{where}.multiple_median must be above 0")
        if not 0 < entry.get("sde_margin_typical", 0.5) <= 1:
            raise ConfigError(f"{where}.sde_margin_typical must be between 0 and 1")
        out[key.strip().lower()] = Industry(**{k: v if k == "multiple_basis" else float(v) for k, v in entry.items()})
    return out


def parse_config(data: dict) -> Config:
    a = _section(data, "assumptions", Assumptions)
    note = _section(data, "seller_note", SellerNote, flags=("include_in_dscr",))
    salary = _section(data, "manager_salary", ManagerSalary, text=("mode",))
    weights = _section(data, "weights", Weights)
    s = _section(data, "scoring", ScoringSettings)
    sanity = _section(data, "sanity", Sanity)
    year = sanity.min_established_year
    if not math.isfinite(year) or year != int(year) or not 1 <= year <= datetime.MAXYEAR:
        raise ConfigError("sanity.min_established_year must be a whole year")
    sanity = replace(sanity, min_established_year=int(year))
    if sanity.max_scaled_amount <= 0:
        raise ConfigError("sanity.max_scaled_amount must be above 0")

    if not 0 <= a.down_payment <= 1:
        raise ConfigError("assumptions.down_payment must be between 0 and 1")
    if a.term_years <= 0 or note.term_years <= 0:
        raise ConfigError("term_years must be above 0")
    if note.annual_rate < 0 or note.standby_years < 0:
        raise ConfigError("seller_note rate and standby_years cannot be negative")
    _choice("manager_salary.mode", salary.mode, ("scaled", "fixed"))
    if not 0 <= salary.min <= salary.max:
        raise ConfigError("manager_salary needs 0 <= min <= max")

    total = sum(vars(weights).values())
    if not math.isclose(total, 1.0, abs_tol=1e-9):
        raise ConfigError(f"weights must add up to 1.0, got {total}")

    if s.multiple_best >= s.multiple_worst:
        raise ConfigError("scoring.multiple_best must be below multiple_worst")
    if s.benchmark_best_ratio >= s.benchmark_worst_ratio:
        raise ConfigError("scoring.benchmark_best_ratio must be below benchmark_worst_ratio")
    if s.dscr_best <= s.dscr_worst:
        raise ConfigError("scoring.dscr_best must be above dscr_worst")
    if s.cash_return_best <= s.cash_return_worst:
        raise ConfigError("scoring.cash_return_best must be above cash_return_worst")
    if any(v < 0 for v in vars(weights).values()):
        raise ConfigError("weights cannot be negative")
    if not 0 <= s.suspect_sde_cap <= 100:
        raise ConfigError("scoring.suspect_sde_cap must be between 0 and 100")

    port = _table(data, "portfolio")
    if not isinstance(port.get("dir"), str) or not port["dir"].strip():
        raise ConfigError("portfolio.dir must be a folder path, e.g. \"~/Equanta\"")
    limit = port.get("note_max_chars")
    if not (isinstance(limit, int) and not isinstance(limit, bool) and limit > 0):
        raise ConfigError("portfolio.note_max_chars must be a whole number above 0, e.g. 1000")

    return Config(
        a, _loan_rate(data), note, salary, weights, s, sanity, _industries(data),
        port["dir"].strip(), limit, _research(data), _factors(data), _glance(data),
        _verdict(data), _app(data), _recent_days(data), _stress(data), _online(data), _site(data), _usage(data),
        _sba(data), _export(data), _chart(data), _outside(data), _dossier(data), _companies_house(data),
        _plans(data), _addbacks(data), _afford(data), _criteria(data), _pipeline(data), _queue(data),
        _outreach(data), _diligence(data), _digest(data),
    )


def _outside(data: dict) -> OutsideSettings:
    o = _section(data, "outside", OutsideSettings, skip=("fx",))
    weights = [o.weight_reported, o.weight_derived, o.weight_estimate, o.weight_benchmark]
    if any(not 0 <= w <= 1 for w in weights):
        raise ConfigError("outside weights must be between 0 and 1")
    if weights != sorted(weights, reverse=True):
        raise ConfigError("outside weights must not rise from reported to derived to estimate to benchmark")
    if not 0 <= o.estimate_cap <= 100:
        raise ConfigError("outside.estimate_cap must be between 0 and 100")
    if not math.isfinite(o.stale_years) or o.stale_years < 0:
        raise ConfigError("outside.stale_years cannot be negative")
    for key in ("max_figures", "title_max_chars", "chip_title_max_chars", "note_max_chars", "url_max_chars"):
        v = getattr(o, key)
        if not (isinstance(v, int) and v > 0):
            raise ConfigError(f"outside.{key} must be a whole number above 0")
    return replace(o, fx=_fx(data))


CURRENCY_CODE = re.compile(r"[A-Z]{3}")
HOME_CURRENCY = "USD"  # figures are scored in US dollars; it needs no rate
YEAR_KEY = re.compile(r"[0-9]{4}")


def _fx_rate(where: str, v) -> float:
    if not _is_number(v) or not math.isfinite(v) or v <= 0:
        raise ConfigError(f"{where} must be a number above 0")
    return v if isinstance(v, Written) else float(v)


def _fx(data: dict) -> FxSettings:
    t = _table(data, "fx")
    rates = t.get("rates")
    if not isinstance(rates, dict) or not rates:
        raise ConfigError("fx needs at least one [fx.rates.<CODE>] table")
    out = {}
    for code, tbl in rates.items():
        if not CURRENCY_CODE.fullmatch(code) or code == HOME_CURRENCY:
            raise ConfigError(f"fx.rates.{code}: use a three-letter currency code other than {HOME_CURRENCY}")
        if not isinstance(tbl, dict):
            raise ConfigError(f"fx.rates.{code} must be a table")
        quote, source = tbl.get("quote"), tbl.get("source")
        if quote not in FX_QUOTES:
            raise ConfigError(f"fx.rates.{code}.quote must be one of: {', '.join(FX_QUOTES)}")
        if not isinstance(source, str) or (not source.strip() and "peg" not in tbl):
            raise ConfigError(f"fx.rates.{code}.source must name where the {code} rates come from")
        years = {}
        for k, v in tbl.items():
            if k in ("quote", "source", "peg"):
                continue
            if not YEAR_KEY.fullmatch(k):
                raise ConfigError(f"fx.rates.{code}: unknown key {k!r}; use quote, source, peg or a four-digit year")
            years[int(k)] = _fx_rate(f"fx.rates.{code}.{k}", v)
        peg = _fx_rate(f"fx.rates.{code}.peg", tbl["peg"]) if "peg" in tbl else None
        if peg is not None and years:
            raise ConfigError(f"fx.rates.{code}: give a peg or year rates, not both")
        if peg is None and not years:
            raise ConfigError(f"fx.rates.{code} needs a peg or at least one year = rate line")
        out[code] = FxCurrency(quote, source.strip(), years, peg)
    month = t.get("prior_year_until_month")
    if not (isinstance(month, int) and not isinstance(month, bool) and 1 <= month <= 12):
        raise ConfigError("fx.prior_year_until_month must be a month number from 1 to 12")
    return FxSettings(out, month)


DOSSIER_YEARS = (1000, 2999)  # the year range in [dossier] must be four digits inside this
DOSSIER_MAX_LAW_DIGITS = 6  # law_number_max_digits may not go above this
DOSSIER_WORD_LISTS = {  # key -> the shape each word must have
    "law_words": r"[A-Z][a-z]+", "year_lead_words": r"[a-z]+", "follow_words": r"[a-z]+"}


_HOST_NAME = re.compile(r"[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?")
_TAG_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_]*")
_DOC_LINK_FIELDS = {"{number}", "{transaction}"}


def _companies_house(data: dict) -> CompaniesHouseSettings:
    t = _table(data, "companies_house")
    for key in CompaniesHouseSettings.__dataclass_fields__:
        if key not in t:
            raise ConfigError(f"missing companies_house.{key}")
    for key in ("api_host", "document_host"):
        if not is_https_origin(t[key]) or urllib.parse.urlsplit(t[key]).port is not None:
            raise ConfigError(f"companies_house.{key} must be a plain https address, like https://api.example.gov.uk")
    hosts = t["redirect_hosts"]
    if not isinstance(hosts, list) or not all(isinstance(h, str) and _HOST_NAME.fullmatch(h) for h in hosts):
        raise ConfigError("companies_house.redirect_hosts must be a list of host names, like \"files.example.gov.uk\"")
    suffix = t["source_host_suffix"]
    if not (isinstance(suffix, str) and suffix.startswith(".") and _HOST_NAME.fullmatch(suffix[1:])):
        raise ConfigError("companies_house.source_host_suffix must start with a dot, like \".example.gov.uk\"")
    marker = t["source_path_marker"]
    if not (isinstance(marker, str) and marker.startswith("/") and marker.endswith("/") and len(marker) > 2):
        raise ConfigError("companies_house.source_path_marker must be a path part like \"/filing-history/\"")
    link = t["document_link"]
    if not (isinstance(link, str) and link.startswith("https://")
            and set(re.findall(r"\{[^}]*\}", link)) == _DOC_LINK_FIELDS):
        raise ConfigError("companies_house.document_link must be an https link holding {number} and {transaction}")
    for key in ("timeout_seconds", "rate_limit_window_seconds"):
        if not _is_number(t[key]) or not math.isfinite(t[key]) or t[key] <= 0:
            raise ConfigError(f"companies_house.{key} must be a number above 0")
    for key in ("max_redirects", "rate_limit_requests", "max_requests_per_lookup", "max_json_bytes",
                "max_document_bytes", "max_facts", "filing_items", "search_items", "text_max_chars"):
        v = t[key]
        if not (isinstance(v, int) and not isinstance(v, bool) and v > 0):
            raise ConfigError(f"companies_house.{key} must be a whole number above 0")
    tags = {}
    for key in ("turnover_tags", "profit_tags", "assets_tags", "period_end_tags", "period_start_tags",
                "accounts_types"):
        v = t[key]
        if not (isinstance(v, list) and v and all(isinstance(x, str) and _TAG_NAME.fullmatch(x) for x in v)):
            raise ConfigError(f"companies_house.{key} must be a list of tag names, like [\"TurnoverRevenue\"]")
        tags[key] = tuple(v)
    scales = t["allowed_scales"]
    if not (isinstance(scales, list) and scales and all(isinstance(x, int) and not isinstance(x, bool)
                                                         and x >= 0 for x in scales)):
        raise ConfigError("companies_house.allowed_scales must be a list of powers of ten, like [0, 3, 6]")
    for key in ("annual_days_min", "annual_days_max"):
        v = t[key]
        if not (isinstance(v, int) and not isinstance(v, bool) and v > 0):
            raise ConfigError(f"companies_house.{key} must be a whole number above 0")
    if t["annual_days_min"] > t["annual_days_max"]:
        raise ConfigError("companies_house.annual_days_min must not be above annual_days_max")
    title = t["source_title"]
    if not (isinstance(title, str) and set(re.findall(r"\{[^}]*\}", title)) == {"{number}"}):
        raise ConfigError("companies_house.source_title must be text holding {number}")
    return CompaniesHouseSettings(
        t["api_host"], t["document_host"], tuple(hosts), suffix, marker, link, float(t["timeout_seconds"]),
        t["max_redirects"], t["rate_limit_requests"], float(t["rate_limit_window_seconds"]),
        t["max_requests_per_lookup"], t["max_json_bytes"], t["max_document_bytes"], t["max_facts"],
        t["filing_items"], t["search_items"], t["text_max_chars"], **tags,
        allowed_scales=tuple(scales), annual_days_min=t["annual_days_min"],
        annual_days_max=t["annual_days_max"], source_title=title)


def _dossier(data: dict) -> DossierLimits:
    t = _table(data, "dossier")
    vals = {}
    for key in DossierLimits.__dataclass_fields__:
        v = t.get(key)
        if key in DOSSIER_WORD_LISTS:
            shape = DOSSIER_WORD_LISTS[key]
            if not (isinstance(v, list) and v and all(isinstance(w, str) and re.fullmatch(shape, w) for w in v)):
                raise ConfigError(f"dossier.{key} must be a list of words like {shape!r}")
            vals[key] = tuple(v)
            continue
        if not (isinstance(v, int) and not isinstance(v, bool) and v > 0):
            raise ConfigError(f"dossier.{key} must be a whole number above 0")
        vals[key] = v
    lo, hi = DOSSIER_YEARS
    for key in ("year_first", "year_last"):
        if not lo <= vals[key] <= hi:
            raise ConfigError(f"dossier.{key} must be a four-digit year from {lo} to {hi}")
    if vals["year_first"] >= vals["year_last"]:
        raise ConfigError("dossier.year_first must be below dossier.year_last")
    if vals["law_number_max_digits"] > DOSSIER_MAX_LAW_DIGITS:
        raise ConfigError(f"dossier.law_number_max_digits must be at most {DOSSIER_MAX_LAW_DIGITS}")
    return DossierLimits(**vals)


def _sba(data: dict) -> SbaSettings:
    t = _table(data, "sba")
    for key in SbaSettings.__dataclass_fields__:
        if key not in t:
            raise ConfigError(f"missing sba.{key}")
    sop, eff = t["sop"], t["effective"]
    if not (isinstance(sop, str) and sop.strip()):
        raise ConfigError("sba.sop must be text like \"50 10 8.1\"")
    if not isinstance(eff, datetime.date) or isinstance(eff, datetime.datetime):
        raise ConfigError("sba.effective must be a date like 2026-10-01")
    for key in ("min_equity_injection", "min_dscr", "qoe_price_threshold", "appraisal_price_threshold",
                "max_term_years_business", "max_loan", "max_limited_equity_share"):
        if not _is_number(t[key]) or t[key] <= 0:
            raise ConfigError(f"sba.{key} must be a number above 0")
    # a share of 1 or more would leave no bank loan (or divide by zero), so it must stay below 1
    if t["min_equity_injection"] >= 1:
        raise ConfigError("sba.min_equity_injection must be a share above 0 and below 1")
    if t["max_limited_equity_share"] >= 1:
        raise ConfigError("sba.max_limited_equity_share must be a share above 0 and below 1")
    months = t["seller_consultant_max_months"]
    if not (isinstance(months, int) and not isinstance(months, bool) and months > 0):
        raise ConfigError("sba.seller_consultant_max_months must be a whole number above 0")
    if t["appraisal_price_threshold"] >= t["qoe_price_threshold"]:
        raise ConfigError("sba.appraisal_price_threshold must be below sba.qoe_price_threshold")
    url = t["lender_match_url"]
    if not _is_sba_link(url):
        raise ConfigError("sba.lender_match_url must be an https link on sba.gov, like https://www.sba.gov/page")
    return SbaSettings(sop.strip(), eff, t["min_equity_injection"], t["min_dscr"], t["qoe_price_threshold"],
                       t["appraisal_price_threshold"], t["max_term_years_business"], months,
                       t["max_loan"], t["max_limited_equity_share"], url)


def _is_sba_link(v) -> bool:
    """True for an https link whose host is sba.gov or a subdomain of it (no userinfo, no port)."""
    if not isinstance(v, str) or v != v.strip() or any(c.isspace() or c in '"<>' for c in v):
        return False
    try:
        parts = urllib.parse.urlsplit(v)
        host, port = parts.hostname, parts.port
    except ValueError:
        return False
    if parts.scheme != "https" or not host or port is not None or "@" in parts.netloc:
        return False
    return host == "sba.gov" or host.endswith(".sba.gov")


def _afford(data: dict) -> AffordSettings:
    t = _table(data, "afford")
    for key in AffordSettings.__dataclass_fields__:
        if key not in t:
            raise ConfigError(f"missing afford.{key}")
        if not _is_number(t[key]) or t[key] <= 0:
            raise ConfigError(f"afford.{key} must be a number above 0")
    return AffordSettings(t["price_step"], t["max_cash"])


def _criteria(data: dict) -> CriteriaSettings:
    t = _table(data, "criteria")
    for key in CriteriaSettings.__dataclass_fields__:
        if key not in t:
            raise ConfigError(f"missing criteria.{key}")
        if not _is_number(t[key]) or not math.isfinite(t[key]) or t[key] <= 0:
            raise ConfigError(f"criteria.{key} must be a number above 0")
    for key in ("max_industries", "industry_max_chars"):
        if not isinstance(t[key], int):
            raise ConfigError(f"criteria.{key} must be a whole number above 0")
    if t["max_hours"] > HOURS_IN_WEEK:
        raise ConfigError(f"criteria.max_hours must be at most {HOURS_IN_WEEK} (the hours in a week)")
    return CriteriaSettings(t["max_amount"], t["max_hours"], t["max_industries"], t["industry_max_chars"])


def _pipeline(data: dict) -> PipelineSettings:
    t = _table(data, "pipeline")
    values = {}
    for key in PipelineSettings.__dataclass_fields__:
        v = t.get(key)
        if not (isinstance(v, int) and not isinstance(v, bool) and v > 0):
            raise ConfigError(f"pipeline.{key} must be a whole number above 0")
        values[key] = v
    if values["due_min_year"] >= values["due_max_year"]:
        raise ConfigError("pipeline.due_min_year must be below due_max_year")
    return PipelineSettings(**values)


def _queue(data: dict) -> QueueSettings:
    t = _table(data, "queue")
    values = {}
    for key in QueueSettings.__dataclass_fields__:
        v = t.get(key)
        if not (isinstance(v, int) and not isinstance(v, bool) and v > 0):
            raise ConfigError(f"queue.{key} must be a whole number above 0")
        values[key] = v
    return QueueSettings(**values)


_SENDER = re.compile(r"[^@\s<>\"',;]+@[^@\s<>\"',;]+")  # one plain address: nothing that adds a header or a recipient


def _digest(data: dict) -> DigestSettings:
    d = _section(data, "digest", DigestSettings, text=("from_address", "api_url"))
    for key in DigestSettings.__dataclass_fields__:
        v = getattr(d, key)
        if key not in ("from_address", "api_url") and not (isinstance(v, int) and not isinstance(v, bool) and v > 0):
            raise ConfigError(f"digest.{key} must be a whole number above 0")
    if not _SENDER.fullmatch(d.from_address):
        raise ConfigError("digest.from_address must be one plain email address")
    parts = urllib.parse.urlsplit(d.api_url)
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.password or parts.query or parts.fragment:
        raise ConfigError("digest.api_url must be an https address with no login, query or fragment")
    return d


def _diligence(data: dict) -> DiligenceSettings:
    t = _table(data, "diligence")
    for key in DiligenceSettings.__dataclass_fields__:
        if key not in t:
            raise ConfigError(f"missing diligence.{key}")
        if not _is_number(t[key]) or not math.isfinite(t[key]) or t[key] <= 0:
            raise ConfigError(f"diligence.{key} must be a number above 0")
    if t["owner_hours_min"] > HOURS_IN_WEEK:
        raise ConfigError(f"diligence.owner_hours_min must be at most {HOURS_IN_WEEK} (the hours in a week)")
    return DiligenceSettings(t["lease_cover_ratio"], t["owner_hours_min"])


def _outreach(data: dict) -> OutreachSettings:
    t = _table(data, "outreach")
    values = {}
    for key in OutreachSettings.__dataclass_fields__:
        v = t.get(key)
        if not (isinstance(v, int) and not isinstance(v, bool) and v > 0):
            raise ConfigError(f"outreach.{key} must be a whole number above 0")
        values[key] = v
    return OutreachSettings(**values)


def _addbacks(data: dict) -> AddbackSettings:
    t = _table(data, "addbacks")
    for key in ("max_rows", "max_label_chars", "form_blank_rows"):
        v = t.get(key)
        if not (isinstance(v, int) and not isinstance(v, bool) and v > 0):
            raise ConfigError(f"addbacks.{key} must be a whole number above 0")
    raw = t.get("categories")
    if not isinstance(raw, dict) or not raw:
        raise ConfigError("missing [addbacks.categories.*] sections")
    cats = {}
    for key, c in raw.items():
        where = f"addbacks.categories.{key}"
        if not isinstance(c, dict):
            raise ConfigError(f"{where} must be a table")
        for field in ("label", "treatment", "proof", "source"):
            if not isinstance(c.get(field), str):
                raise ConfigError(f"{where}.{field} must be text")
        label, treatment, proof, source = (c[f].strip() for f in ("label", "treatment", "proof", "source"))
        if not label:
            raise ConfigError(f"{where}.label cannot be empty")
        _choice(f"{where}.treatment", treatment, ADDBACK_TREATMENTS)
        if treatment != "accepted" and not proof:
            raise ConfigError(f"{where}.proof cannot be empty unless the treatment is accepted")
        if not source.startswith(("http://", "https://", "ASSUMPTION")):
            raise ConfigError(f"{where}.source must be a link or start with ASSUMPTION")
        cats[key] = AddbackCategory(key, label, treatment, proof, source)
    return AddbackSettings(cats, t["max_rows"], t["max_label_chars"], t["form_blank_rows"])


def _export(data: dict) -> ExportSettings:
    e = _section(data, "export", ExportSettings)
    for key in ExportSettings.__dataclass_fields__:
        v = getattr(e, key)
        if not (isinstance(v, int) and not isinstance(v, bool) and 0 <= v <= EXPORT_MAX_DECIMALS):
            raise ConfigError(f"export.{key} must be a whole number from 0 to {EXPORT_MAX_DECIMALS}")
    return e


def _chart(data: dict) -> ChartSettings:
    c = _section(data, "chart", ChartSettings)
    for key in ("visible_rows", "tick_target"):
        v = getattr(c, key)
        if not (isinstance(v, int) and not isinstance(v, bool) and v > 0):
            raise ConfigError(f"chart.{key} must be a whole number above 0")
    if c.tick_target < 2:
        raise ConfigError("chart.tick_target must be at least 2")
    if c.zoom_pad < 0:
        raise ConfigError("chart.zoom_pad cannot be negative")
    if not 0 < c.min_span <= 100:
        raise ConfigError("chart.min_span must be above 0 and at most 100")
    return c


def _usage(data: dict) -> UsageSettings:
    u = _section(data, "usage", UsageSettings)
    for key in ("keep_months", "recent_days", "timeout_seconds"):
        v = getattr(u, key)
        if not (isinstance(v, int) and not isinstance(v, bool) and v > 0):
            raise ConfigError(f"usage.{key} must be a whole number above 0")
    return u


def _whole(name: str, v) -> int:
    if not (isinstance(v, int) and not isinstance(v, bool) and v > 0):
        raise ConfigError(f"{name} must be a whole number above 0")
    return v


def _plan(data: dict, key: str) -> Plan:
    t = data.get(key)
    if not isinstance(t, dict):
        raise ConfigError(f"missing [plans.{key}] section")
    where = f"plans.{key}"
    p = _section({where: t}, where, Plan, text=("name",))
    if not p.name.strip():
        raise ConfigError(f"{where}.name must be the plan's name")
    for field in ("monthly", "yearly"):
        v = getattr(p, field)
        if not (math.isfinite(v) and v > 0):
            raise ConfigError(f"{where}.{field} must be a price above 0")
    if p.yearly >= 12 * p.monthly:  # a yearly plan must save money, or "Save x%" would be false
        raise ConfigError(f"{where}.yearly must be below twelve months at the monthly price")
    for field in ("checks", "deep_dives", "ratings"):
        _whole(f"{where}.{field}", getattr(p, field))
    return p


def _plans(data: dict) -> PlansSettings:
    t = _table(data, "plans")
    vals = {k: _whole(f"plans.{k}", t.get(k)) for k in
            ("trial_days", "reminder_days", "charge_report_days", "example_listings", "example_months")}
    if vals["reminder_days"] > vals["trial_days"]:
        raise ConfigError("plans.reminder_days cannot be more than plans.trial_days")
    gold, diamond = _plan(t, "gold"), _plan(t, "diamond")
    if not (diamond.monthly > gold.monthly and diamond.yearly > gold.yearly):
        raise ConfigError("plans.diamond must cost more than plans.gold")
    for field in ("checks", "deep_dives", "ratings"):
        if getattr(diamond, field) <= getattr(gold, field):
            raise ConfigError(f"plans.diamond.{field} must be above plans.gold.{field}")
    return PlansSettings(gold=gold, diamond=diamond, **vals)


def _online(data: dict) -> OnlineSettings:
    o = _section(data, "online", OnlineSettings, text=("reader_model",))
    if not o.reader_model.strip():
        raise ConfigError("online.reader_model must be a model name")
    for key in OnlineSettings.__dataclass_fields__:
        v = getattr(o, key)
        if key == "reader_max_retries":
            if not (isinstance(v, int) and v >= 0):
                raise ConfigError("online.reader_max_retries must be a whole number, 0 or more")
        elif key != "reader_model" and not (isinstance(v, int) and v > 0):
            raise ConfigError(f"online.{key} must be a whole number above 0")
    return o


def is_https_origin(v) -> bool:
    """True for https://host or https://host:port and nothing more (no path, userinfo, query or fragment)."""
    if not isinstance(v, str):
        return False
    try:
        parts = urllib.parse.urlsplit(v)
        host, port = parts.hostname, parts.port
    except ValueError:
        return False
    if parts.scheme != "https" or not host or parts.path or parts.query or parts.fragment or "@" in parts.netloc:
        return False
    shown = f"[{host}]" if ":" in host else host
    return v == f"https://{shown}" + (f":{port}" if port is not None else "")


IPV6_BITS = 128  # an IPv6 address is 128 bits long (RFC 4291)
SECURITY_TXT_MAX_DAYS = 364  # RFC 9116 section 2.5.5: Expires should be less than a year ahead
# ASSUMPTION: one day. A Retry-After of days would tell clients to stay away through a short outage
RETRY_AFTER_MAX_SECONDS = 86400
STATIC_IMMUTABLE_MAX_SECONDS = 31536000  # RFC 2616 section 14.21: servers should not give an expiry more than one year ahead
# a same-origin path of plain segments: one leading slash, no "//", quotes, spaces, "?" or "#"
_ANALYTICS_PATH = re.compile(r"/[A-Za-z0-9._~-]+(?:/[A-Za-z0-9._~-]+)*")
def analytics_path_ok(value) -> bool:
    """True for a plain same-origin script path. Used when settings load, and again by the site."""
    return isinstance(value, str) and bool(_ANALYTICS_PATH.fullmatch(value)) and ".." not in value.split("/")


_HEX_COLOUR = re.compile(r"#[0-9a-fA-F]{6}")
_SITE_PATH = re.compile(r"/(?:[A-Za-z0-9._~-]+(?:/[A-Za-z0-9._~-]+)*)?")  # "/" or plain segments, nothing to break out of XML
_FEATURE = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")  # a Permissions-Policy feature name: nothing to break out of a header
_CONTACT = re.compile(r"[^@\s<>\"']+@[^@\s<>\"']+\.[^@\s<>\"']+")  # one plain address, nothing to break out of HTML


def _site(data: dict) -> SiteSettings:
    t = _table(data, "site")
    vals = {}
    for key in SiteSettings.__dataclass_fields__:
        v = t.get(key)
        if key == "google_origin":
            if not is_https_origin(v):
                raise ConfigError("site.google_origin must be a web origin like https://accounts.google.com")
        elif key == "contact_email":
            if not (isinstance(v, str) and _CONTACT.fullmatch(v)):
                raise ConfigError("site.contact_email must be an email address like hello@example.com")
        elif key == "postal_address":
            if not isinstance(v, str):
                raise ConfigError("site.postal_address must be text (blank until the owner supplies one)")
            v = v.strip()
        elif key == "analytics_enabled":
            if not isinstance(v, bool):
                raise ConfigError("site.analytics_enabled must be true or false")
        elif key == "analytics_script_path":
            blank_ok = t.get("analytics_enabled") is False and v == ""
            if not blank_ok and not analytics_path_ok(v):
                raise ConfigError("site.analytics_script_path must be a path on this site such as /abc123/script.js "
                                  "(one leading slash, no quotes or spaces); it is needed when analytics_enabled is true")
        elif key == "base_url":
            if not is_https_origin(v):
                raise ConfigError("site.base_url must be a web address like https://example.com (https, no path or trailing slash)")
        elif key in ("theme_color", "background_color"):
            if not (isinstance(v, str) and _HEX_COLOUR.fullmatch(v)):
                raise ConfigError(f"site.{key} must be a colour like #0a0a0a")
        elif key == "sitemap_paths":
            if not (isinstance(v, list) and v and all(isinstance(p, str) and _SITE_PATH.fullmatch(p) for p in v)):
                raise ConfigError("site.sitemap_paths must be a list of site paths like [\"/\", \"/privacy\"]")
            if any(seg in (".", "..") for p in v for seg in p.split("/")):
                raise ConfigError("site.sitemap_paths must not contain . or .. segments")
            blocked = [p for p in v if p.startswith(DISALLOWED)]
            if blocked:  # robots.txt keeps crawlers out of these, so listing them would contradict it
                raise ConfigError(f"site.sitemap_paths lists {blocked[0]}, which robots.txt disallows")
            v = tuple(v)
        elif key == "permissions_denied":
            if not (isinstance(v, list) and v and all(isinstance(f, str) and _FEATURE.fullmatch(f) for f in v)
                    and len(set(v)) == len(v)):
                raise ConfigError("site.permissions_denied must be a list of feature names like [\"camera\", \"usb\"], "
                                  "each once")
            v = tuple(v)
        elif key in ("trusted_proxy_hops", "trusted_proxy_hops_vercel"):
            if not (isinstance(v, int) and not isinstance(v, bool) and v >= 0):
                raise ConfigError(f"site.{key} must be a whole number, 0 or more")
        elif not (isinstance(v, int) and not isinstance(v, bool) and v > 0):
            raise ConfigError(f"site.{key} must be a whole number above 0")
        elif key == "preview_port" and v > 65535:
            raise ConfigError("site.preview_port must be a port number (1 to 65535)")
        elif key == "ipv6_prefix_bits" and v > IPV6_BITS:
            raise ConfigError(f"site.ipv6_prefix_bits must be 1 to {IPV6_BITS}")
        elif key == "security_txt_days" and v > SECURITY_TXT_MAX_DAYS:
            raise ConfigError(f"site.security_txt_days must be 1 to {SECURITY_TXT_MAX_DAYS}")
        elif key == "static_immutable_seconds" and v > STATIC_IMMUTABLE_MAX_SECONDS:
            raise ConfigError(f"site.static_immutable_seconds must be 1 to {STATIC_IMMUTABLE_MAX_SECONDS}")
        elif key == "static_immutable_seconds" and v < t.get("static_cache_seconds", 0):
            raise ConfigError("site.static_immutable_seconds must not be shorter than site.static_cache_seconds")
        elif key == "retry_after_seconds" and v > RETRY_AFTER_MAX_SECONDS:
            raise ConfigError(f"site.retry_after_seconds must be 1 to {RETRY_AFTER_MAX_SECONDS}")
        vals[key] = v
    if vals["early_access_max_per_window_total"] < vals["early_access_max_per_window"]:
        raise ConfigError("site.early_access_max_per_window_total must be at least site.early_access_max_per_window")
    if vals["signin_max_failures_per_email"] < vals["signin_max_failures"]:
        raise ConfigError("site.signin_max_failures_per_email must be at least site.signin_max_failures")
    if vals["signin_idle_seconds"] > vals["cookie_max_age_seconds"]:
        raise ConfigError("site.signin_idle_seconds must not be longer than site.cookie_max_age_seconds")
    return SiteSettings(**vals)


def _app(data: dict) -> AppSettings:
    t = _table(data, "app")
    vals = {}
    for key in AppSettings.__dataclass_fields__:
        v = t.get(key)
        if not (isinstance(v, int) and not isinstance(v, bool) and v > 0):
            raise ConfigError(f"app.{key} must be a whole number above 0")
        vals[key] = v
    return AppSettings(**vals)


def _recent_days(data: dict) -> int:
    days = _table(data, "changes").get("recent_days")
    if not (isinstance(days, int) and not isinstance(days, bool) and days > 0):
        raise ConfigError("changes.recent_days must be a whole number above 0, e.g. 7")
    return days


def _glance(data: dict) -> GlanceSettings:
    g = _section(data, "glance", GlanceSettings)
    if not 0 <= g.concern_at < g.good_at <= 100:
        raise ConfigError("glance needs 0 <= concern_at < good_at <= 100")
    if not (isinstance(g.max_points, int) and g.max_points > 0):
        raise ConfigError("glance.max_points must be a whole number above 0")
    return g


def _stress(data: dict) -> StressSettings:
    t = _table(data, "stress")
    if "haircuts" not in t:
        raise ConfigError("missing stress.haircuts")
    h = t["haircuts"]
    if not (isinstance(h, list) and h and all(_is_number(x) and 0 < x < 1 for x in h)
            and all(a < b for a, b in zip(h, h[1:]))):
        raise ConfigError("stress.haircuts must be a list of fractions above 0 and below 1, smallest first, "
                          "such as [0.10, 0.20, 0.30]")
    # the two cut-offs are plain numbers; _section reads them from a copy without the list
    rest = {"stress": {k: v for k, v in t.items() if k != "haircuts"}}
    s = _section(rest, "stress", _StressCutoffs)
    if not 0 <= s.concern_below < s.good_at <= 1:
        raise ConfigError("stress needs 0 <= concern_below < good_at <= 1")
    if not 0 < s.what_if_cut < 1:
        raise ConfigError("stress.what_if_cut must be a fraction above 0 and below 1, such as 0.20")
    return StressSettings(s.concern_below, s.good_at, tuple(h), float(s.what_if_cut))


def _verdict(data: dict) -> VerdictSettings:
    v = _section(data, "verdict", VerdictSettings)
    if not 0 <= v.watch_at < v.call_at < v.move_at <= 100:
        raise ConfigError("verdict needs 0 <= watch_at < call_at < move_at <= 100")
    n = v.min_rated_to_rush
    if not (isinstance(n, int) and 0 <= n <= 4):
        raise ConfigError("verdict.min_rated_to_rush must be a whole number from 0 to 4")
    if not (isinstance(v.max_sources, int) and not isinstance(v.max_sources, bool) and v.max_sources > 0):
        raise ConfigError("verdict.max_sources must be a whole number above 0")
    return v


def _factors(data: dict) -> Factors:
    f = _section(data, "factors", Factors)
    w = f.weights
    if any(v < 0 for v in w.values()):
        raise ConfigError("factors weights cannot be negative")
    if not math.isclose(sum(w.values()), 1.0, abs_tol=1e-9):
        raise ConfigError(f"factors weights must add up to 1.0, got {sum(w.values())}")
    if not 0 <= f.unrated_score <= 100:
        raise ConfigError("factors.unrated_score must be between 0 and 100")
    if not (isinstance(f.reason_max_chars, int) and f.reason_max_chars > 0):
        raise ConfigError("factors.reason_max_chars must be a whole number above 0")
    return f


def _research(data: dict) -> ResearchLimits:
    t = _table(data, "research")
    vals = {}
    for key in ResearchLimits.__dataclass_fields__:
        v = t.get(key)
        if not (isinstance(v, int) and not isinstance(v, bool) and v > 0):
            raise ConfigError(f"research.{key} must be a whole number above 0")
        vals[key] = v
    return ResearchLimits(**vals)


CONFIG_NAME = "config.toml"
# The config.toml that ships with Equanta: src/equanta/config.py -> repo folder
SHIPPED_CONFIG = Path(__file__).resolve().parents[2] / CONFIG_NAME
CONFIG_HELP = "settings file (default: config.toml here, else the one that ships with Equanta)"


def find_config(arg: Path | None) -> Path:
    """--config as given; else config.toml in this folder, else the shipped one."""
    if arg is not None:
        return arg
    here = Path(CONFIG_NAME)
    if here.is_file():
        return here
    if SHIPPED_CONFIG.is_file():
        return SHIPPED_CONFIG
    raise ConfigError(
        f"config file not found: looked for {here.resolve()} and {SHIPPED_CONFIG}. "
        "Pass --config with the path to your settings file")


def load_config(path: str | Path) -> Config:
    path = Path(path)
    try:
        with path.open("rb") as f:
            data = tomllib.load(f, parse_float=Written)
    except FileNotFoundError:
        raise ConfigError(f"config file not found: {path}") from None
    except tomllib.TOMLDecodeError as e:
        raise ConfigError(f"config file is not valid TOML: {e}") from None
    return parse_config(data)
