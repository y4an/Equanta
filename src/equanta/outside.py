"""Figures found outside a listing: filings, registries, press, databases.

Claude finds and saves them; Equanta checks, stores, fills and scores them.
A figure never overwrites listing text. It fills a blank or invalid listing
field, goes through the same parser and sanity checks as listing text, and is
labelled and weighted by how far it can be trusted (kind, then age).
Text comes from web pages, so it is cleaned here and escaped wherever shown.
"""

import datetime
import re
from decimal import Decimal, InvalidOperation
import unicodedata
from dataclasses import replace
from typing import NamedTuple
from urllib.parse import urlsplit

from .config import Config, FxSettings, OutsideSettings, Sanity, rate_text
from .evidence import AMOUNT, MAX_QUOTE, _candidates, _same, check_quotes
from .ingest import parse_row, to_number
from .models import FIELD_NAMES, KINDS, OLD_FIGURE, OUTSIDE_FIELDS, Listing, OutsideFigure
from .portfolio import PortfolioError, checked_link, safe_url
from .research import _one_line

# which kinds each field accepts. Equanta never estimates what a business is worth, and an SDE
# is a reported or derived figure; a benchmark margin times revenue is not one.
ALLOWED_KINDS = {
    "asking_price": ("reported",),
    "revenue": KINDS,
    "sde": ("reported", "derived"),
    "years_in_business": ("reported", "derived", "estimate"),
    "established_year": ("reported", "derived", "estimate"),
}
# listing fields a figure can fill
FILLABLE = ("asking_price", "revenue", "sde", "years_in_business")
KEYS = ("field", "value", "kind", "quote", "source_url", "source_title", "as_of", "note", "currency", "year", "scale")
# `filed_by` is written only by code that builds a figure from filed accounts (filed=True); no typed or
# uploaded figure may carry it. `added` is stamped on save.
FILED_BY = "companies_house"
STORED_KEYS = KEYS + ("added", "filed_by")
# the note on a code-built filed figure (companies_house.filed_figures); also how an old, unmarked one is told
FILED_NOTE = "Filed accounts, tagged turnover, scale applied by code"
PROVE_FILED = ("figures read from Companies House filed accounts are in pounds and are saved only by Equanta's "
               "own code. A typed or uploaded figure cannot come from there or carry that mark. Nothing is converted.")

AS_OF = re.compile(r"[0-9]{4}(-[0-9]{2}-[0-9]{2})?")
DAYS_IN_YEAR = 365.25  # calendar constant, for the age of a figure

AMOUNT_FIELDS = ("asking_price", "revenue", "sde")
# a figure in another currency is converted to US dollars from the rates in [fx]; a marker for any
# currency must agree with the currency code the figure states
CURRENCY = re.compile(
    r"[€£¥₹₩₽₺₪₫₱฿₦]"
    r"|(?<![A-Za-z])(?:C|A|NZ|HK|S|CA|AU|R)\$"
    r"|\b(?:EUR|GBP|CHF|CAD|AUD|NZD|AED|SAR|INR|JPY|CNY|RMB|HKD|SGD|SEK|NOK|DKK|PLN|CZK|HUF|MXN|BRL|ZAR"
    r"|KRW|TRY|RUB|ILS|THB|IDR|MYR|PHP|TWD|NGN|EGP|QAR|KWD|BHD|OMR)\b"
    r"|\b(?i:euros?|pounds? sterling|yuan|rupees?|dirhams?|yen|riyals?|francs?)\b"
    # short local markers count only right before or after an amount, so "R&D" or a name is never caught
    r"|(?<![A-Za-z])(?:Rs\.?|kr\.?|zł|Rp|RM|Dhs?|SR|QR|KD|BD|Fr\.?|R)(?=\s?\d)"
    r"|(?<=\d)(?:\s?(?i:mm|thousand|million|billion|k|m|b))?\s?(?P<after>Rs|kr|zł|Rp|RM|Dhs?|SR|QR|KD|BD|Fr)\b")
# a derived note that names where a margin came from is not arithmetic on reported figures
MARGIN_WORDS = re.compile(r"\b(?:benchmark\w*|industry|averag\w*|typical\w*|median|assum\w*|estimat\w*)\b",
                          re.IGNORECASE)

HOME = "USD"  # figures are scored in US dollars
# "$" and "US$" are markers too: a figure stated in euros must not sit beside a dollar amount
# (a bare "$" can be US dollars or another dollar currency; "US$" and "USD" are US dollars only)
DOLLAR = re.compile(r"(?<![A-Za-z])US\$|\bUSD\b|(?<![A-Za-z])\$")
DOLLAR_CODES = frozenset("USD CAD AUD NZD SGD HKD".split())
# Equanta reads plain digits with k, M or B only. For another currency these are refused, never guessed:
# a comma that is not a thousands separator ("33,5M"), a scale word it does not read ("4 crore",
# "2,5 Mrd", "5 Mio"), and a scale letter glued to a code ("MEUR", "TSEK")
DECIMAL_COMMA = re.compile(r"(?<=\d),(?=\d)(?!\d{3}(?!\d))")
SCALE_WORD = re.compile(
    r"(?<![A-Za-z])\d[\d.,]*\s?(?i:mio|mrd|mdr|mld|mia|mn|mln|bn|bln|tn|tsd|crores?|cr|lakhs?|lacs?|millionen|"
    r"millones|milliarden|milliards?|miljoner|miljarder|miljard|tusen|trillions?)\.?(?![A-Za-z])")
GLUED_SCALE = re.compile(
    r"(?<![A-Za-z])[TMKBtmkb](?:EUR|GBP|CHF|CAD|AUD|NZD|AED|SAR|INR|JPY|CNY|RMB|HKD|SGD|SEK|NOK|DKK|PLN|CZK|HUF"
    r"|MXN|BRL|ZAR|KRW|TRY|RUB|ILS|THB|IDR|MYR|PHP|TWD|NGN|EGP|QAR|KWD|BHD|OMR|USD)\b")
# a dot followed by exactly three digits is a thousands separator in much of Europe ("125.000 €")
DOT_THOUSANDS = re.compile(r"(?<=\d)\.(?=\d{3}(?!\d))")
# the accounts state their amounts in thousands: "£'000", "000s", "(000)", "in thousands", "in Tausend"
THOUSANDS_HEADER = re.compile(
    r"['’‘`]000|(?<![\d,.])000s?(?![\d,.])|\bin\s+(?:thousands|tausend|milliers|miles|duizend)\b", re.IGNORECASE)
# the word (letters of any script) glued right after an amount; a word after a space is left to the
# strict check (STRAY), so "€12.5M revenue" is fine
AFTER_AMOUNT = re.compile(r"([^\W\d_]+)")
CURRENCY_WORDS = frozenset(("pound", "pounds", "sterling"))
FORMAT_HELP = ("Write the amount in the source's own digits with k, M or B, e.g. 33.5M or 1,500,000, "
               "and quote the line that shows it. If the source writes it another way, leave the figure out. "
               "Equanta never guesses a conversion.")
CODE = re.compile(r"[A-Z]{3}")
YEAR = re.compile(r"[0-9]{4}")

# Strict grammar for an amount in another currency. The deny-lists above are kept as extra defence;
# this is the rule that decides. The amount is one token: digits, optional ",ddd" groups, optional
# decimals (1 or 2, or more only before a scale), then optional k, M, MM, B, thousand, million or
# billion, the scales Equanta reads. A currency marker or code may sit on either side.
_LETTER = r"[^\W\d_]"  # a letter of any script
_SCALE = r"(?i:thousand|million|billion|mm|k|m|b)(?!" + _LETTER + ")"
TOKEN = re.compile(r"(?<!\d)(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+(?= ?" + _SCALE + r")|\.\d{1,2})? ?(?:" + _SCALE + ")?")
SIGNED_TOKEN = re.compile(r"[-−]?" + TOKEN.pattern)
# characters that split digit groups in other countries: spaces of every kind, apostrophes, comma, dot,
# and any other punctuation or symbol (Unicode P*, S* and Z*), e.g. "33·500", "33٬500", "33′500"
SEPARATORS = frozenset(" \t\u00a0\u2007\u2009\u202f\u200b\u2060'’‘`´,._")


def _separator(ch: str) -> bool:
    return bool(ch) and (ch in SEPARATORS or unicodedata.category(ch)[0] in "PSZ")
_CODES = ("EUR|GBP|CHF|CAD|AUD|NZD|AED|SAR|INR|JPY|CNY|RMB|HKD|SGD|SEK|NOK|DKK|PLN|CZK|HUF|MXN|BRL|ZAR"
          "|KRW|TRY|RUB|ILS|THB|IDR|MYR|PHP|TWD|NGN|EGP|QAR|KWD|BHD|OMR|USD")
_SYMBOL = r"[€£¥₹₩₽₺₪₫₱฿₦$]"
_CODE_ALONE = r"(?<![A-Za-z])(?:" + _CODES + r")"
# scale and unit words Equanta does not read, in any case, glued to anything but another letter
_WORDS = (r"(?i:thousands?|millions?|billions?|trillions?|mn|mm|bn|bln|mln|mio|mrd|mdr|mld|tn|tsd|tys|mnkr|mdkr|"
          r"ths|thsd|cror\w*|tusind\w*|t\.?kr|hundreds?|"
          r"tkr|mkr|mill(?=\.)|bio(?=\.)|mil|mila|mille|milliers|miles(?= de\b)|tausend|tusen|duizend|tuhat\w*|"
          r"tysi\w*|tisíc\w*|milion\w*|miljo\w*|milh\w*|mill[oó]n\w*|million\w*|milliard\w*|miliard\w*|"
          r"miljard\w*|milyon\w*|milyar\w*|miliar\w*|milli[oó]\w*|milliárd\w*|crores?|cr|lakhs?|lacs?|thou|ezer|"
          r"juta|ribu|triệu|tỷ|nghìn|ngàn|млн|млрд|тыс\w*|тис\w*|милл?ион\w*|миллиард\w*|мільйон\w*|мільярд\w*|"
          r"хиљ\w*|εκατ\w*|δισ\w*|χιλ\w*)")
# scale words in scripts written without spaces, or whose letters Python's word rules split: anywhere
_ANYWHERE = r"ล้าน|พัน|लाख|करोड़|करोड|हज़ार|हजार|مليون|مليار|ألف|آلاف|מיליון|מיליארד|אלף"
# single scale letters, and short words that are also ordinary words ("MD says", "Mia"): they count only
# next to a digit, currency, bracket or colon
_L1 = "(?:(?i:mds?|mia|grand|bin|mii|mill|bill?|lk|kilo\\w*|mega\\w*|giga\\w*)|[mkbtMKBT])"
_DASH = r"[\-‐‑‒–—]"
STRAY = [re.compile(p) for p in (
    r"(?<!" + _LETTER + r")(?P<s>" + _WORDS + r")\.?(?!" + _LETTER + ")",
    r"(?<![A-Za-z])(?i:" + _CODES + r")(?P<s>" + _WORDS + r")(?!" + _LETTER + ")",  # "EURmn", "GBPbn"
    r"(?<!" + _LETTER + r")(?P<s>" + _WORDS + r")\.?(?=(?i:" + _CODES + r")(?![A-Za-z]))",  # "MioEUR"
    r"[億亿万萬千仟兆억]|" + _ANYWHERE,
    r"\d ?(?P<s>[만천조])",
    r"\d ?" + _DASH + r"? ?(?P<s>" + _L1 + r")(?!" + _LETTER + ")",  # "33.5t", "12-m", "12 – m"
    r"(?<!" + _LETTER + r")(?P<s>" + _L1 + r")\.? ?" + _DASH + r"? ?(?=\d)",  # "m 33.5"
    r"(?:" + _SYMBOL + "|" + _CODE_ALONE + r") ?(?P<s>" + _L1 + r")(?!" + _LETTER + ")",  # "€m", "EUR m"
    r"(?<![A-Za-z])(?i:" + _CODES + r")(?P<s>" + _L1 + r")(?!" + _LETTER + ")",  # "EURm", "eurm"
    r"(?<!" + _LETTER + r")(?P<s>" + _L1 + r")\.? ?(?=" + _SYMBOL + "|(?:" + _CODES + r")(?![A-Za-z]))",  # "k€", "M EUR"
    r"(?<!" + _LETTER + r")(?P<s>" + _L1 + r")(?=(?i:" + _CODES + r")(?![A-Za-z]))",  # "MEUR", "teur"
    r"[(\[] ?(?P<s>" + _L1 + r")(?!" + _LETTER + ")",  # "(m)"
    r"(?<!" + _LETTER + r")(?P<s>" + _L1 + r") ?(?=[)\]:])",  # "m:", "(in m)"
    r"(?i:\bin) (?P<s>" + _L1 + r")(?!" + _LETTER + ")",  # "in m"
    r"\d (?P<s>th)\.?(?!" + _LETTER + r")|(?<!" + _LETTER + r")(?P<t>th)\.(?!" + _LETTER + ")",  # "12 th.", not "4th"
)]
# a letter, digit, letter word such as "B2B" is not an amount with a scale
B2B = re.compile(r"(?<!" + _LETTER + r")[A-Za-z]\d[A-Za-z](?!" + _LETTER + ")")
# a bare year is not an amount, so a scale letter after it ("2024 m: 33.5") is a header, not its own
BARE_YEAR = re.compile(r"(?:1[89]|20)\d\d(?![\d.,])")
REQUOTE = 'Quote just the amount with its currency, e.g. "Revenue €33.5M".'
# a multiplier written next to the figures: "(×1000)", "(x1,000)", "(10^6 EUR)"
MULTIPLIER = re.compile(r"(?:(?<!" + _LETTER + r")[xX×*]|(?i:\btimes)) ?1(?:[,. ’']?000)+|10 ?(?:\^|\*\*) ?[-+]?\d"
                        r"|(?:(?<!" + _LETTER + r")[xX×]|(?i:\btimes)) ?10+(?![\d%.,])")  # "x10 6", "times 100"
# the word after an amount, after a space or a quote mark, slash or tilde ("€12 'k'", "€12/k", "€12~M")
NEXT_LATIN = re.compile(r"(?P<gap> ?)(?P<sym>['\"’‘`´/~\\|^*]*) ?(?P<word>[A-Za-z]+)\.?(?!" + _LETTER + ")")
# short words that may follow an amount; any other word of 1-5 letters could be a scale ("mill", "ths")
NEXT_OK = frozenset("in of for to from and vs the a at on up was per net total is or by with over as than but "
                    "sales gross ebit pa year years yr fy ytd down rose grew fell while after last this so now "
                    "today since until under via mid loss cash deal plus ex excl only each opex capex ltm ttm "
                    "yoy".split())
# a period or comparison right after the amount: "H1", "Q3", "y/y"
NEXT_PERIOD = re.compile(r" ?(?:[HQhq][1-4]|[yY]/[yY])(?![\w/])")
# what each marker can mean (a marker such as "kr" or "Rs" is shared by several currencies)
_RUPEE, _DIRHAM, _RIYAL, _FRANC, _KRONA = ("INR PKR LKR NPR", "AED MAD", "SAR QAR OMR YER", "CHF XAF XOF",
                                          "SEK NOK DKK ISK")
MARKERS = {key: frozenset(codes.split()) for keys, codes in (
    ("€ euro euros", "EUR"), ("£ pound sterling|pounds sterling", "GBP"), ("¥", "JPY CNY"), ("₹", "INR"),
    ("₩", "KRW"), ("₽", "RUB"), ("₺", "TRY"), ("₪", "ILS"), ("₫", "VND"), ("₱", "PHP"), ("฿", "THB"),
    ("₦", "NGN"), ("c$ ca$", "CAD"), ("a$ au$", "AUD"), ("nz$", "NZD"), ("hk$", "HKD"), ("s$", "SGD"),
    ("r$", "BRL"), ("yuan rmb", "CNY"), ("yen", "JPY"), ("rupee rupees rs", _RUPEE),
    ("dirham dirhams dh dhs", _DIRHAM), ("riyal riyals", _RIYAL), ("franc francs fr", _FRANC), ("kr", _KRONA),
    ("zł", "PLN"), ("rp", "IDR"), ("rm", "MYR"), ("sr", "SAR"), ("qr", "QAR"), ("kd", "KWD"), ("bd", "BHD"),
    ("r", "ZAR"))
    for key in (keys.replace("pound sterling|pounds sterling", "pound_sterling pounds_sterling").split())}

# currency names that are not markers in CURRENCY: a country adjective names one currency on its own
# ("Danish", "Canadian dollars"); "dollars" and "kroner" are shared by several
_ADJECTIVES = {"british": "GBP", "swiss": "CHF", "swedish": "SEK", "norwegian": "NOK", "danish": "DKK",
               "canadian": "CAD", "australian": "AUD", "new zealand": "NZD", "singapore": "SGD",
               "singaporean": "SGD", "hong kong": "HKD", "indian": "INR", "japanese": "JPY", "chinese": "CNY",
               "south african": "ZAR", "emirati": "AED", "uae": "AED", "saudi": "SAR", "qatari": "QAR"}
_MONEY = r"(?:dollars?|francs?|kron[aeo]r?|rupees?|pounds?|riyals?|dirhams?|yen|yuan|rand|renminbi)"
ADJECTIVE = re.compile(r"(?i)(?<![^\W\d_])(" + "|".join(sorted(_ADJECTIVES, key=len, reverse=True)) + r")"
                       r"(?P<money> " + _MONEY + r")?(?![^\W\d_])")
NAME_WORDS = [(re.compile(r"(?i)(?<![^\W\d_])(?:" + words + r")(?![^\W\d_])"), frozenset(codes.split()))
              for words, codes in (("pounds?|sterling", "GBP"), ("dollars?", " ".join(DOLLAR_CODES)),
                                   ("kronor|krona", "SEK ISK"), ("kroner|krone", "NOK DKK"), ("rand", "ZAR"),
                                   ("renminbi", "CNY"))]
ANY_CODE = re.compile(r"(?<![A-Za-z])(?:" + _CODES + r")(?![A-Za-z])")

# --- a source that states its figures in thousands, millions or billions (P74) ---
# The scale a source states for a table or line is read only from these shapes (allow-list; anything
# else is not a scale phrase). `w` marks the scale words: they are all that is taken out of the quote
# before the currency checks run, so a currency sign or name inside the phrase ("£ thousands",
# "thousands of pounds") stays and counts as the quote's currency. A bare "000" is never a phrase.
# The power of ten is the meaning of the word.
SCALE_POWER = {"thousands": 3, "millions": 6, "billions": 9}
_SIGN = r"[$£€]"
_CUR = r"(?P<c>us\s+dollars?|dollars?|pounds?(?:\s+sterling)?|euros?|(?-i:" + _CODES + r"))"


def _words(scale: str) -> list[str]:
    one = scale[:-1] + "s?"
    return [rf"\b(?P<w>in\s+{one})\b", rf"\((?P<w>{one})\)", rf"\b(?P<w>{one}\s+of)\s+{_CUR}\b",
            rf"{_SIGN}\s?(?P<w>{one})\b"]


SCALE_PHRASES = {name: [re.compile(p, re.IGNORECASE) for p in _words(name)] for name in SCALE_POWER}
SCALE_PHRASES["thousands"] += [re.compile(p, re.IGNORECASE) for p in (
    rf"{_SIGN}(?P<w>['’‘`]000)(?![\d,.])", rf"{_SIGN}(?P<w>000s?)(?![\d,.A-Za-z])",
    r"(?<!\d)(?<!\d[ ,.])(?P<w>['’‘`]000s)(?![\d,.A-Za-z])", r"\((?P<w>000s)\)")]


class ScalePhrase(NamedTuple):
    start: int
    end: int
    names: frozenset  # the scales it names (one, unless the text is unclear)
    words: tuple  # (start, end) of the scale words inside it
    currencies: tuple  # currency names inside it, e.g. ("pounds",)


def scale_phrases(text: str) -> list[ScalePhrase]:
    """Each stated scale in the text. Phrases that overlap are one phrase."""
    found = []
    for name, patterns in SCALE_PHRASES.items():
        for rx in patterns:
            for m in rx.finditer(text):
                c = m.group("c") if "c" in rx.groupindex and m.group("c") else ""
                found.append([m.start(), m.end(), {name}, [m.span("w")], [c] if c else []])
    found.sort(key=lambda x: x[:2])
    out: list[list] = []
    for item in found:
        if out and item[0] < out[-1][1]:
            out[-1][1] = max(out[-1][1], item[1])
            out[-1][2] |= item[2]
            out[-1][3] += item[3]
            out[-1][4] += item[4]
        else:
            out.append(item)
    return [ScalePhrase(s, e, frozenset(n), tuple(w), tuple(c)) for s, e, n, w, c in out]


SCALE_HELP = ('Quote the line that states the scale, with exactly one scale phrase (e.g. "($ in millions)"), '
              'give the value exactly as the source writes it, and set "scale" to thousands, millions or billions.')
PLAIN_NUMBER = re.compile(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?")
OWN_SCALE = re.compile(r"\s?(?:thousand|million|billion|mm|bn|k|m|b)(?![A-Za-z])", re.IGNORECASE)
_MONTH = (r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sep(?:t(?:ember)?)?"
          r"|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)")
YEAR_AFTER = re.compile(r"(?:\b" + _MONTH + r"\.?|\bin|\bfor|\bfy)\s*$", re.IGNORECASE)
DAY_BEFORE = re.compile(r"(?:st|nd|rd|th)?\s+" + _MONTH + r"\b", re.IGNORECASE)
NUMBER_TOKEN = re.compile(r"\d[\d,]*(?:\.\d+)?")
SENTENCE_END = re.compile(r"[?!;]|\.(?!\d)")


def _plain_decimal(d: Decimal) -> str:
    text = f"{d:f}"
    return text.rstrip("0").rstrip(".") if "." in text else text


def scaled_amount(value: str, scale: str) -> Decimal | None:
    """The full amount a raw value stands for when its source states figures in `scale`."""
    plain = _strip_markers(value)
    if not PLAIN_NUMBER.fullmatch(plain):
        return None
    return Decimal(plain.replace(",", "")) * Decimal(10) ** SCALE_POWER[scale]


def scale_label(shown: str, scale: str) -> str:
    """e.g. "205.82 million (source states figures in millions)"."""
    return f"{shown} {scale[:-1]} (source states figures in {scale})"


def _other_numbers(quote: str, own: list[tuple[int, int]]) -> list[str]:
    """Number-like tokens in the quote that are not the value or part of the scale phrase. A year after
    a month name, "in", "for" or "FY", a day before a month name, and "Q1" or "H2" are not amounts."""
    out = []
    for m in NUMBER_TOKEN.finditer(quote):
        if any(a <= m.start() and m.end() <= b for a, b in own):
            continue
        t = m.group(0)
        if re.fullmatch(r"(?:1[89]|20)\d\d", t) and YEAR_AFTER.search(quote[:m.start()]):
            continue
        if re.fullmatch(r"[0-9]{1,2}", t) and DAY_BEFORE.match(quote, m.end()):
            continue
        if re.fullmatch(r"[1-4]", t) and quote[max(m.start() - 1, 0):m.start()] in ("Q", "q", "H", "h"):
            continue
        out.append(t)
    return out


def _scale_of(f: dict, field: str, kind: str, value: str, quote: str, note: str,
              sanity: Sanity) -> tuple[str, str, str]:
    """(the scale name, the quote with its scale words taken out, a refusal to raise later) for a figure.
    A figure that sets `scale` is accepted only when its quote is one clause with exactly one scale phrase,
    the one named, and one number: the value, a plain number as the source writes it. Only the scale words
    come out of the quote the currency checks read, so they run exactly as before on the rest. A figure
    that does not set `scale` but whose quote states one gets a refusal with a hint, raised after the
    currency checks so a figure in another currency keeps those messages first."""
    raw = f.get("scale")
    if raw is not None and not (isinstance(raw, str) and (raw == "" or raw in SCALE_POWER)):
        raise PortfolioError(f"{field}: scale must be one of: {', '.join(SCALE_POWER)} (or left out).")
    scale = raw or ""
    stated = scale_phrases(quote)
    unclear = None
    if any(scale_phrases(t) for t in (value, note)):
        unclear = f"{field}: the value or note states a scale. Put the scale phrase only in the quote. {SCALE_HELP}"
    elif len(stated) > 1:
        unclear = (f"{field}: the quote has more than one scale phrase, so Equanta cannot tell which applies. "
                   f"{SCALE_HELP}")
    if unclear:
        if scale:
            raise PortfolioError(unclear)
        return "", quote, unclear
    if not scale:
        if not stated:
            return "", quote, ""
        p = stated[0]
        hint = f'Set "scale": "{next(iter(p.names))}"' if len(p.names) == 1 else "Quote a clearer line"
        return "", quote, (f"{field}: the quote states its figures in {'/'.join(sorted(p.names))} "
                           f"(\"{quote[p.start:p.end]}\"), so the number is not the full amount. "
                           f"{hint} and give the value exactly as the source writes it, or quote a line that "
                           "shows the full amount.")
    if field not in AMOUNT_FIELDS:
        raise PortfolioError(f"{field}: scale applies only to {', '.join(AMOUNT_FIELDS)}.")
    if kind == "derived":
        raise PortfolioError(f"{field}: a derived figure cannot use scale. Save the reported figure with its "
                             "scale instead.")
    if not stated:
        raise PortfolioError(f"{field}: scale is {scale} but the quote does not state a scale. {SCALE_HELP}")
    p = stated[0]
    if p.names != {scale}:
        raise PortfolioError(f"{field}: the quote states its figures in {'/'.join(sorted(p.names))} but scale is "
                             f"{scale}. {SCALE_HELP}")
    stated_code = f.get("currency").upper() if isinstance(f.get("currency"), str) and f.get("currency") else HOME
    for word in p.currencies:  # "thousands of pounds" names a currency: it must be the stated one
        if not any(stated_code in codes for _, codes, _ in _currency_names(word)):
            raise PortfolioError(f"{field}: the scale phrase names {word} but the currency is {stated_code}. "
                                 "State the currency the source uses.")
    plain = _strip_markers(value)
    if not PLAIN_NUMBER.fullmatch(plain):
        if re.search(r"[A-Za-z]", plain):
            raise PortfolioError(f"{field}: the value \"{value[:40]}\" has a scale of its own, but the source "
                                 f"already states figures in {scale}. Give the plain number as written, e.g. "
                                 f"\"205.82\".")
        raise PortfolioError(f"{field}: \"{value[:40]}\" is not a plain number. Give it as the source writes "
                             "it, e.g. \"205.82\".")
    if plain.count(",") >= 2:
        raise PortfolioError(f"{field}: {plain} already looks like a full amount, but the source states figures "
                             f"in {scale}. Give the number as the source writes it in that table.")
    seen = list(re.finditer(r"(?<![\d.,])" + re.escape(plain) + r"(?!\d|[.,]\d)", quote))
    if not seen:
        raise PortfolioError(f"{field}: the value {plain} is not in the quote as written. Copy the number exactly "
                             "as the quote shows it.")
    if len(seen) > 1:
        raise PortfolioError(f"{field}: the value {plain} appears more than once in the quote. {SCALE_HELP}")
    m = seen[0]
    why = _crowded(quote, m.start(), m.end())
    if why == "digits":
        raise PortfolioError(f"{field}: the value {plain} has digits right next to it (\"{quote[max(m.start() - 4, 0):m.end() + 4]}\""
                             "), so it may be part of a bigger number written with spaces, apostrophes or dots. "
                             f"{SCALE_HELP}")
    if why or OWN_SCALE.match(quote, m.end()):
        raise PortfolioError(f"{field}: the value {plain} is glued to another word or scale in the quote, which "
                             f"states figures in {scale}. Quote the line as the source writes it. {SCALE_HELP}")
    between = quote[p.end:m.start()] if p.end <= m.start() else quote[m.end():p.start]
    if SENTENCE_END.search(between):
        raise PortfolioError(f"{field}: a sentence ends between the scale phrase and the value, so the scale may "
                             f"belong to something else. Quote one clause. {SCALE_HELP}")
    extra = _other_numbers(quote, [(m.start(), m.end()), (p.start, p.end)])
    if extra:
        raise PortfolioError(f"{field}: the quote has another number besides the value (\"{extra[0]}\"). Quote "
                             f"just the line with the value and its scale. {SCALE_HELP}")
    full = Decimal(plain.replace(",", "")) * Decimal(10) ** SCALE_POWER[scale]
    if full > Decimal(str(sanity.max_scaled_amount)):
        raise PortfolioError(f"{field}: {plain} {scale[:-1]} is more than Equanta accepts for a scaled figure "
                             f"({sanity.max_scaled_amount:,.0f}, sanity.max_scaled_amount); the scale may be wrong.")
    seen_quote = quote
    for s, e in sorted(p.words, reverse=True):
        seen_quote = seen_quote[:s] + " " + seen_quote[e:]
    return scale, " ".join(seen_quote.split()), ""


# personal data is refused: an email address, a phone number, a LinkedIn personal profile
EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+", re.ASCII)
PHONE = re.compile(
    r"\+\d[\d ().-]{7,}\d|\(\d{2,4}\)[ .-]?\d{3,4}[ .-]?\d{3,4}|\b\d{3}[-.]\d{3,4}[-.]\d{4}\b", re.ASCII)
PERSONAL_LINK = re.compile(r"linkedin\.com/(in|pub)/", re.IGNORECASE)
PERSONAL = "Not saved: it holds personal data (an email address, phone number or personal profile link)."


def label(field: str) -> str:
    return FIELD_NAMES.get(field, field)


def _date(as_of: str) -> datetime.date:
    # a year alone counts as the last day of that year, the kindest reading for its age
    if len(as_of) == 4:
        return datetime.date(int(as_of), 12, 31)
    return datetime.date.fromisoformat(as_of)


def as_of_ok(as_of: str, sanity: Sanity, today: str) -> bool:
    if not AS_OF.fullmatch(as_of):
        return False
    try:
        d = _date(as_of)
    except ValueError:
        return False
    year = int(as_of[:4])
    return sanity.min_established_year <= year <= datetime.date.fromisoformat(today).year \
        and (len(as_of) == 4 or d <= datetime.date.fromisoformat(today))


def is_stale(as_of: str, today: str, ocfg: OutsideSettings) -> bool:
    age = (datetime.date.fromisoformat(today) - _date(as_of)).days / DAYS_IN_YEAR
    return age > ocfg.stale_years


def counted_kind(kind: str, stale: bool) -> str:
    """The kind a figure counts as: one lower when it is old (benchmark is the bottom)."""
    if not stale:
        return kind
    return KINDS[min(KINDS.index(kind) + 1, len(KINDS) - 1)]


def _marker_codes(m: re.Match) -> frozenset:
    """The currency codes a marker found by CURRENCY can stand for."""
    key = " ".join((m.group("after") or m.group(0)).split()).rstrip(".")
    if CODE.fullmatch(key):
        return frozenset((key,))
    return MARKERS.get(key.lower().replace(" ", "_"), frozenset())


def _markers(*texts: str) -> list[tuple[str, frozenset]]:
    return [(m.group("after") or m.group(0), _marker_codes(m)) for m in CURRENCY.finditer(" ".join(texts))]


def _strip_markers(value: str) -> str:
    """The amount without its currency marker, e.g. "€33.5M" -> "33.5M"; "12m Fr" keeps its "m"."""
    def keep(m: re.Match) -> str:
        return m.group(0)[: m.start("after") - m.start(0)] if m.group("after") else ""
    return " ".join(DOLLAR.sub("", CURRENCY.sub(keep, value)).split())


class Rate:
    """A conversion rate as the source quotes it, and how to show it."""

    def __init__(self, code: str, year: str, fx: FxSettings | None):
        self.problem = ""
        self.usd_per_unit = 0.0
        self.text = self.source = ""
        cur = fx.currencies.get(code) if fx else None
        if cur is None:
            have = ", ".join(sorted(fx.currencies)) if fx else "none"
            self.problem = f"Equanta has no {code} exchange rate in its settings (fx.rates). Supported: {have}."
            return
        quoted = cur.rate(int(year))
        if quoted is None:
            years = ", ".join(str(y) for y in sorted(cur.years))
            self.problem = f"Equanta has no {code} exchange rate for {year} in its settings (fx.rates.{code}). Years it has: {years}."
            return
        self.usd_per_unit = cur.usd_per_unit(quoted)
        written = rate_text(quoted)  # as config writes it, e.g. 1.0820
        self.text = f"{written} USD/{code}" if cur.quote == "usd_per_unit" else f"{written} {code}/USD"
        if cur.peg is None:
            self.source = f"{cur.source} {year} average"
        else:
            self.source = f"{code} peg ({cur.source or 'assumption'})"


SYMBOLS = {"EUR": "€", "GBP": "£"}  # other currencies are shown with their code, e.g. "AED 120M"


def original_amount(code: str, value: str) -> str:
    return f"{SYMBOLS[code]}{value}" if code in SYMBOLS else f"{code} {value}"


def _allowed_after(run: str, code: str, fx: FxSettings | None) -> bool:
    """True if a word right after an amount is a currency word or code (the scales Equanta reads are
    already part of the amount)."""
    return (run.lower().replace(" ", "_") in MARKERS or run.lower() in CURRENCY_WORDS
            or CURRENCY.fullmatch(run) is not None or run == code or bool(fx and run in fx.currencies))


def _check_format(field: str, value: str, quote: str, note: str, code: str, fx: FxSettings | None) -> None:
    """Refuse the number formats of other countries that Equanta would misread."""
    text = " ".join((value, quote, note))
    for m in re.finditer(r"\d[\d.,]*\d|\d", text):
        shown = text[m.start():m.end() + 3].strip()
        if DECIMAL_COMMA.search(m.group(0)):
            raise PortfolioError(f"{field}: \"{shown}\" has a comma that is not a thousands separator, so "
                                 f"Equanta cannot read it safely. {FORMAT_HELP}")
        if DOT_THOUSANDS.search(m.group(0)):
            raise PortfolioError(f"{field}: \"{shown}\" has a dot that may be a thousands separator, not a decimal "
                                 f"point, so Equanta cannot read it safely. {FORMAT_HELP}")
    m = THOUSANDS_HEADER.search(text)
    if m:
        raise PortfolioError(f"{field}: the source states its amounts in thousands (\"{m.group(0).strip()}\"), so the "
                             "number in the quote is not the full amount. Leave the figure out unless the source "
                             "also gives the full amount in plain digits. Equanta never guesses a conversion.")
    m = SCALE_WORD.search(text) or GLUED_SCALE.search(text)
    if m:
        raise PortfolioError(f"{field}: Equanta cannot read the scale in \"{m.group(0).strip()}\". {FORMAT_HELP}")
    # allow-list: glued to the amount itself only a scale Equanta reads (already part of the amount) or a
    # currency word or code may follow; any other word or script could be a scale it cannot read
    number = to_number(_strip_markers(value))
    for where in (quote, note) if number is not None else ():
        for a in AMOUNT.finditer(where):
            n = to_number(a.group("num"))
            if n is None or not _same(abs(n), abs(number)):
                continue
            after = AFTER_AMOUNT.match(where, a.end())
            if after and not _allowed_after(after.group(1), code, fx):
                raise PortfolioError(
                    f"{field}: the amount \"{a.group('num').strip()}\" is followed by \"{after.group(1)}\", which Equanta "
                    f"does not read as a scale or a currency. {FORMAT_HELP} Quote just the amount, "
                    "e.g. \"Revenue €33.5M\".")
    _strict_amount(field, value, quote, note, code)


def _marker_spans(text: str, code: str) -> list[tuple[int, int]]:
    """Where currency markers sit in the text, including the stated code glued to a number ("EUR33.5M")."""
    spans = [m.span("after") if m.group("after") else m.span() for m in CURRENCY.finditer(text)]
    spans += [m.span() for m in DOLLAR.finditer(text)]
    spans += [m.span() for m in re.finditer(r"(?<![A-Za-z])" + re.escape(code) + r"(?![A-Za-z])", text)]
    return spans


def _token_spans(text: str, code: str) -> list[tuple[int, int, int, int]]:
    """Each amount token as (start, end) with its markers, and (start, end) of the number itself."""
    markers = _marker_spans(text, code)
    out = []
    for m in TOKEN.finditer(text):
        s, e = m.span()
        e -= text[s:e].endswith(" ")  # the optional space before a scale that was not there
        start, end = s, e
        for ms, me in markers:  # one marker on each side, right next to it or one space away
            if me == s or (me == s - 1 and text[s - 1] == " "):
                start = min(start, ms)
            if ms == e or (ms == e + 1 and text[e] == " "):
                end = max(end, me)
        out.append((start, end, s, e))
    return out


def _crowded(text: str, start: int, end: int) -> str:
    """What sits next to a token that makes it unsafe: a digit, a separator then a digit, or a letter."""
    left, right = text[max(0, start - 2):start], text[end:end + 2]
    if left[-1:].isdigit() or (_separator(left[-1:]) and left[:-1][-1:].isdigit() and len(left) == 2):
        return "digits"
    if right[:1].isdigit() or (_separator(right[:1]) and right[1:2].isdigit()):
        return "digits"
    for ch in (left[-1:], right[:1]):
        if ch and re.fullmatch(_LETTER, ch):
            return ch
    return ""


YEAR_BEFORE = re.compile(r"(?<![\d.,'’])(?:19\d\d|20\d\d|2100)\s+$")


def _year_before_dollar(value: str, text: str, start: int, end: int) -> bool:
    """US dollars only: a listing table writes "2023 $1,500,000". A four-digit year (1900 to 2100) and
    whitespace right before a value that starts with a dollar sign is not part of the number."""
    return (value.lstrip().startswith(("$", "US$")) and text[start:end].startswith(("$", "US$"))
            and YEAR_BEFORE.search(text[:start]) is not None)


def _crowded_right(text: str, end: int) -> str:
    """What sits right after a token that makes it unsafe (the right-hand half of _crowded)."""
    right = text[end:end + 2]
    if right[:1].isdigit() or (_separator(right[:1]) and right[1:2].isdigit()):
        return "digits"
    return right[:1] if right[:1] and re.fullmatch(_LETTER, right[:1]) else ""


def _strict_amount(field: str, value: str, quote: str, note: str, code: str) -> None:
    """The strict grammar for a figure in another currency (see TOKEN). The value must be one plain
    token in the quote (or, for a derived figure, the note), with nothing that splits digit groups
    next to it, and no scale or unit Equanta does not read anywhere else in the quote or note.
    The text is checked as written and again in its plain (NFKC) form; both must pass."""
    texts = (value, quote, note)
    for t in texts:
        for ch in t:
            if unicodedata.category(ch) == "Cf":  # zero-width joiner, word joiner, BOM, soft hyphen
                raise PortfolioError(f"{field}: the text has an invisible formatting character (U+{ord(ch):04X}), so "
                                     f"Equanta cannot read the amount safely. Quote it without hidden characters. "
                                     f"{REQUOTE} Equanta never guesses a conversion.")
            if unicodedata.decomposition(ch).startswith(("<super>", "<sub>")):
                raise PortfolioError(f"{field}: the text has a raised or lowered character (\"{ch}\"), which may be "
                                     f"a power of ten such as 10⁶. {REQUOTE} Equanta never guesses a conversion.")
    _strict_core(field, value, quote, note, code)
    plain = tuple(" ".join(unicodedata.normalize("NFKC", t).split()) for t in texts)
    if plain != texts:  # look-alike letters and digits ("ｍ", "３") must pass in their plain form too
        _strict_core(field, *plain, code)


def _strict_core(field: str, value: str, quote: str, note: str, code: str) -> None:
    for where in (quote, note):
        m = MULTIPLIER.search(where)
        if m:
            raise PortfolioError(f"{field}: the text states a multiplier (\"{m.group(0)}\"), so the number in the "
                                 f"quote is not the full amount. {REQUOTE} Equanta never guesses a conversion.")
    plain = _strip_markers(value)
    if not SIGNED_TOKEN.fullmatch(plain) or to_number(plain.lstrip("-−")) is None:
        raise PortfolioError(f"{field}: \"{value[:40]}\" is not a plain amount. {FORMAT_HELP} {REQUOTE}")
    number = to_number(plain.lstrip("-−"))
    for where in (quote, note):
        m = THOUSANDS_HEADER.search(where)
        if m:
            raise PortfolioError(f"{field}: the source states its amounts in thousands (\"{m.group(0).strip()}\"), "
                                 f"so the number is not the full amount. {REQUOTE} Equanta never guesses a conversion.")
    found = None  # (which text, span) of the amount
    for i, where in enumerate((quote, note)):
        tokens = _token_spans(where, code)
        same = [t for t in tokens if _same(to_number(where[t[2]:t[3]]) or 0.0, number)]
        if not same:
            continue
        found = (i, same[0][:2])
        if len(same) > 1:
            raise PortfolioError(f"{field}: the amount {plain} appears more than once in the quote, so Equanta "
                                 f"cannot tell which one is meant. {REQUOTE} Equanta never guesses a conversion.")
        start, end, _, num_end = same[0]
        why = _crowded(where, start, end)
        if why == "digits" and code == HOME and _year_before_dollar(value, where, start, end):
            why = _crowded_right(where, num_end)
        if why == "digits":
            near = where[max(0, start - 4):end + 4]
            raise PortfolioError(f"{field}: the amount \"{where[start:end]}\" has digits right next to it (\"{near}\"), "
                                 "so it may be part of a bigger number written with spaces, apostrophes or dots. "
                                 f"{FORMAT_HELP} {REQUOTE}")
        if why:
            raise PortfolioError(f"{field}: the amount \"{where[start:end]}\" is glued to \"{why}\", which Equanta does "
                                 f"not read as a currency or a scale. {FORMAT_HELP} {REQUOTE}")
        nxt = re.match(r" (\S+)", where[end:])
        next_word = (where[start:end], nxt.group(1).strip(".,;:!?()[]{}\"'") if nxt else "", where[end:])
        break
    if found is None:
        # e.g. "33.5" in "33.5 m" (read as 33.5M), or "1,00,000"
        raise PortfolioError(f"{field}: \"{plain}\" does not appear in the quote as one plain amount. Copy the "
                             f"amount exactly as the source states it, with its scale. {FORMAT_HELP} {REQUOTE}")
    for i, where in enumerate((quote, note)):
        # a scale letter belongs to another amount only if that amount is clean and not a bare year
        own = [(s, e) for s, e, ns, ne in _token_spans(where, code)
               if (i, (s, e)) == found or (not _crowded(where, s, e) and not BARE_YEAR.match(where, ns, ne))]
        own += [m.span() for m in B2B.finditer(where)]
        for pattern in STRAY:
            for m in pattern.finditer(where):
                g = next((k for k in ("s", "t") if k in pattern.groupindex and m.group(k)), None)
                s, e = m.span(g) if g else m.span()
                if not any(a <= s and e <= b for a, b in own):
                    raise PortfolioError(
                        f"{field}: the text shows a scale or unit Equanta does not read (\"{where[s:e]}\") outside "
                        "the amount, so the number may be in thousands or millions. Leave the figure out if the "
                        f"source gives no plain amount. {REQUOTE} Equanta never guesses a conversion.")
    # the word after the amount: plain English words are fine ("revenue", "vs"); a word with any other
    # letters ("тыс.", "millió") may be a scale not listed above, so only this currency's own name passes
    amount, word, rest = next_word

    def own_currency(w: str) -> bool:
        return any(code in codes for _, codes, _ in _currency_names(w))
    if any(ch.isalpha() and not ch.isascii() for ch in word) and not own_currency(word):
        raise PortfolioError(f"{field}: the amount \"{amount}\" is followed by \"{word}\", which Equanta does not "
                             f"read as a currency or a scale, so it may be a scale. {FORMAT_HELP} {REQUOTE}")
    # a short Latin word ("mill", "ths", "Lk"), or any word behind a quote mark, slash or tilde, must be
    # an ordinary word on NEXT_OK or this currency's name
    m = NEXT_LATIN.match(rest)
    if m and (m.group("gap") or m.group("sym")) and not NEXT_PERIOD.match(rest):
        w = m.group("word")
        if (m.group("sym") or len(w) <= 5) and w.lower() not in NEXT_OK and not own_currency(w):
            raise PortfolioError(f"{field}: the amount \"{amount}\" is followed by \"{m.group(0).strip()}\", which "
                                 f"Equanta does not read as a currency or a scale, so it may be a scale. "
                                 f"{FORMAT_HELP} {REQUOTE}")


def _currency_of(f: dict, field: str, value: str, quote: str, note: str, as_of: str,
                 cfg: Config) -> tuple[str, str, str]:
    """(code, year, value without its marker) for a figure, or ("", "", value) for US dollars.
    Refuses a marker that is not the stated currency, and a currency or year Equanta has no rate for."""
    code = _text(f, "currency", "currency").upper()
    raw_year = f.get("year")
    if isinstance(raw_year, bool) or not isinstance(raw_year, (str, int, type(None))):
        raise PortfolioError(f"{field}: year must be the four-digit year the figure refers to")
    year = _one_line(str(raw_year)) if raw_year is not None else ""
    found = _markers(value, quote, note) if field in AMOUNT_FIELDS else []
    if code in ("", HOME):
        if year:
            raise PortfolioError(f"{field}: year is for a figure in another currency; this one is in US dollars.")
        if found:
            raise PortfolioError(f"{field}: this figure is in {found[0][0].strip()}, not US dollars. Give its "
                                 'currency code and year, e.g. "currency": "EUR", "year": 2024, and Equanta '
                                 "will convert it.")
        return "", "", value
    if not CODE.fullmatch(code):
        raise PortfolioError(f"{field}: currency must be a three-letter code such as EUR, not \"{code[:20]}\".")
    if field not in AMOUNT_FIELDS:
        raise PortfolioError(f"{field}: currency applies only to {', '.join(AMOUNT_FIELDS)}.")
    for marker, codes in found:
        if code not in codes:
            raise PortfolioError(f"{field}: the quote shows \"{marker.strip()}\" but the currency is {code}. "
                                 "State the currency the source uses.")
    for m in DOLLAR.finditer(" ".join((value, quote, note))):
        if code not in (DOLLAR_CODES if m.group(0) == "$" else {HOME}):
            raise PortfolioError(f"{field}: the quote shows \"{m.group(0)}\" but the currency is {code}. A dollar "
                                 f"amount is not a {code} amount. Quote the line that shows the {code} figure, or "
                                 "leave currency and year out if the figure is in US dollars.")
    _check_format(field, value, quote, note, code, cfg.outside.fx)
    if not year:
        raise PortfolioError(f"{field}: a {code} figure needs a year (the calendar year it refers to) so Equanta "
                             "can pick that year's average rate.")
    if not YEAR.fullmatch(year):
        raise PortfolioError(f"{field}: year must be four digits, e.g. 2024.")
    year_n, as_of_year = int(year), int(as_of[:4])
    last = cfg.outside.fx.prior_year_until_month if cfg.outside.fx else 0
    prior_ok = len(as_of) == 10 and int(as_of[5:7]) <= last  # a fiscal year that ended early in as_of's year
    if year_n < cfg.sanity.min_established_year or year_n not in ((as_of_year, as_of_year - 1) if prior_ok
                                                                 else (as_of_year,)):
        which = (f"{as_of_year} or {as_of_year - 1} (a fiscal year that ended early in {as_of_year})" if prior_ok
                 else f"{as_of_year}, the as_of year. The year before is accepted only when as_of is a full date "
                      f"(YYYY-MM-DD) in month 1 to {last}")
        raise PortfolioError(f"{field}: year {year} does not fit as_of {as_of}. The year must be {which}, and "
                             f"not before {cfg.sanity.min_established_year}.")
    rate = Rate(code, year, cfg.outside.fx)
    if rate.problem:
        raise PortfolioError(f"{field}: {rate.problem}")
    _check_named(field, code, value, quote, note, set(cfg.outside.fx.currencies))
    return code, year, _strip_markers(value)


def _currency_names(text: str) -> list[tuple[str, frozenset, bool]]:
    """Every way the text names a currency: (as shown, the codes it can mean, whether it is a name
    that must agree with the stated currency and is not already checked as a marker)."""
    out = [(shown, codes, False) for shown, codes in _markers(text)]
    out += [(m.group(0), frozenset((HOME,)) if m.group(0) != "$" else DOLLAR_CODES, False) for m in DOLLAR.finditer(text)]
    out += [(m.group(0), frozenset((m.group(0),)), False) for m in ANY_CODE.finditer(text)]  # also "EUR33.5M"
    for m in ADJECTIVE.finditer(text):
        adj = " ".join(m.group(1).lower().split())
        out.append((m.group(0), frozenset((_ADJECTIVES[adj],)), bool(m.group("money"))))
    for pattern, codes in NAME_WORDS:
        out += [(m.group(0), codes, m.group(0).lower().startswith("dollar")) for m in pattern.finditer(text)]
    return out


# short markers that several currencies share or that look like ordinary words, and the bare words several
# currencies share ("rupees", "dirhams", "riyals", "francs", "dollars"): they never name a currency on their
# own, only the ISO code or the qualified name ("Indian rupees", "UAE dirhams") does
ABBREVIATIONS = frozenset(("rs", "dh", "dhs", "sr", "rupee", "rupees", "dirham", "dirhams", "riyal", "riyals",
                           "franc", "francs", "dollar", "dollars"))
FULL_NAMES = {"INR": "Indian rupees", "AED": "UAE dirhams", "SAR": "Saudi riyals"}


def _check_named(field: str, code: str, value: str, quote: str, note: str, supported: set) -> None:
    """The quote must name the stated currency, and at least once in a way no other supported currency
    (or the US dollar) shares: "kr" alone could be SEK, NOK or DKK; "$" alone could be US dollars.
    Only the source's own words count: a currency in the note or on the value is Claude's, not the
    source's (a "TEUR" table header left out of the quote would make the figure 1000x too small)."""
    for shown, codes, must_agree in _currency_names(" ".join((value, quote, note))):
        if must_agree and code not in codes:
            raise PortfolioError(f"{field}: the quote shows \"{shown.strip()}\" but the currency is {code}. "
                                 "State the currency the source uses.")
    for shown, _, _ in _currency_names(value):
        if shown.strip() not in quote:
            raise PortfolioError(f"{field}: the value shows \"{shown.strip()}\" but the quote does not. Quote the "
                                 "line where the source shows the amount with its currency, e.g. \"Revenue €33.5M\". "
                                 "Equanta never guesses a currency.")
    naming = [(shown, codes) for shown, codes, _ in _currency_names(quote) if code in codes]
    if naming and all(shown.strip(" .").lower() in ABBREVIATIONS for shown, _ in naming):
        shown = naming[0][0].strip()
        full = FULL_NAMES.get(code)
        raise PortfolioError(f"{field}: the quote names the currency only as \"{shown}\", which several currencies "
                             f"share or is an abbreviation. Quote a line that names {code} by {code} or its full name"
                             + (f" (e.g. \"{full}\")" if full else "") + ". Equanta never guesses a currency.")
    if not naming:
        raise PortfolioError(f"{field}: the quote does not show the currency. Quote the line where the amount "
                             f"has its currency ({code}, its symbol or its name), e.g. \"Revenue €33.5M\". "
                             "Equanta never guesses a currency.")
    pool = supported | {HOME, code}
    if not any(codes & pool == {code} for _, codes in naming):
        shown, codes = naming[0]
        others = ", ".join(sorted((codes & pool) - {code}))
        raise PortfolioError(f"{field}: the quote shows only \"{shown.strip()}\" for the currency, which can also "
                             f"mean {others}. Quote a line that names {code} clearly: the code {code}, a marker "
                             "such as C$ or A$, or the full name (e.g. \"Danish kroner\", \"Canadian dollars\"). "
                             "Equanta never guesses a currency.")


def _personal(*texts: str) -> bool:
    return any(EMAIL.search(t) or PHONE.search(t) or PERSONAL_LINK.search(t) for t in texts)


def _field_issue(field: str, value: str, sanity: Sanity, today: str) -> bool:
    """True if the same parser as listing text would not accept this value for this field."""
    trial = parse_row(0, {field: value}, sanity, today)
    if any(i.field == field for i in trial.issues):
        return True
    return getattr(trial, field) is None


def _check_note(field: str, value: str, quote: str, note: str) -> None:
    """A derived figure is arithmetic on reported figures. The result may be in the note; every other
    number in the note must be in the quote, and the note may not lean on a margin from elsewhere."""
    words = MARGIN_WORDS.search(note)
    if words:
        raise PortfolioError(f"{field}: a derived figure may only use numbers from its quote, not an outside "
                             f"margin or average (\"{words.group(0)}\" in the note). Save it as a benchmark "
                             "or estimate if it is one.")
    known = [abs(c) for c in _candidates("revenue", quote) + _candidates("revenue", value)]
    for m in AMOUNT.finditer(note):
        n = to_number(m.group("num"))
        if n is not None and not any(_same(n, k) for k in known):
            raise PortfolioError(f"{field}: the note's number \"{m.group('num').strip()}\" is not in the quote. "
                                 "A derived figure may only use numbers from its quote.")


def _text(f: dict, key: str, what: str) -> str:
    v = f.get(key, "")
    if v is None:
        v = ""
    if not isinstance(v, str):
        raise PortfolioError(f"an outside figure's {what} must be text")
    return _one_line(v)


def _clean_one(f, cfg: Config, today: str, filed: bool = False, strict_usd: bool = True) -> dict:
    o = cfg.outside
    if not isinstance(f, dict):
        raise PortfolioError("each outside figure needs a field, value, kind, quote, source link and as_of")
    if "filed_by" in f:
        raise PortfolioError(f"an outside figure cannot carry a filed_by mark: {PROVE_FILED}")
    unknown = sorted(set(f) - set(KEYS))
    if unknown:
        raise PortfolioError(f"an outside figure has unknown parts: {', '.join(unknown)[:200]}. Use: {', '.join(KEYS)}")
    field = _text(f, "field", "field").lower()
    if field not in OUTSIDE_FIELDS:
        raise PortfolioError(f"outside figure field must be one of: {', '.join(OUTSIDE_FIELDS)}")
    kind = _text(f, "kind", "kind").lower()
    if kind not in KINDS:
        raise PortfolioError(f"outside figure kind must be one of: {', '.join(KINDS)}")
    if kind not in ALLOWED_KINDS[field]:
        extra = " Equanta never estimates what a business is worth." if field == "asking_price" else ""
        raise PortfolioError(f"{field} accepts only {' or '.join(ALLOWED_KINDS[field])} figures, not {kind}.{extra}")
    value, quote, note = _text(f, "value", "value"), _text(f, "quote", "quote"), _text(f, "note", "note")
    if not value:
        raise PortfolioError(f"{field}: the figure has no value")
    if not quote:
        raise PortfolioError(f"{field}: no quote. Give the exact source text the figure came from.")
    if len(quote) > MAX_QUOTE:
        raise PortfolioError(f"{field}: quote too long. Quote only the line the figure is on.")
    if len(note) > o.note_max_chars:
        raise PortfolioError(f"{field}: the note is {len(note)} characters; the limit is "
                             f"{o.note_max_chars} (outside.note_max_chars)")
    if kind == "derived" and not note:
        raise PortfolioError(f"{field}: a derived figure needs a note with its arithmetic, "
                             "e.g. \"revenue 1.8M x reported margin 10% = 180,000\".")
    try:
        url = checked_link(_text(f, "source_url", "source link"))
    except PortfolioError as e:
        raise PortfolioError(f"{field}: {e}") from None
    if not url:
        raise PortfolioError(f"{field}: every figure needs a source link (http or https).")
    if len(url) > o.url_max_chars:
        raise PortfolioError(f"{field}: the source link is {len(url)} characters; the limit is "
                             f"{o.url_max_chars} (outside.url_max_chars)")
    title = _text(f, "source_title", "source name") or urlsplit(url).netloc or url
    if len(title) > o.title_max_chars:
        raise PortfolioError(f"{field}: the source name is {len(title)} characters; the limit is "
                             f"{o.title_max_chars} (outside.title_max_chars)")
    as_of = _text(f, "as_of", "as_of")
    if not as_of_ok(as_of, cfg.sanity, today):
        raise PortfolioError(f"{field}: as_of must be the year or date the figure refers to, as YYYY or "
                             f"YYYY-MM-DD, not in the future and not before {cfg.sanity.min_established_year}.")
    if _personal(value, quote, note, title, url):
        raise PortfolioError(f"{field}: " + PERSONAL)
    ch = cfg.companies_house
    link = urlsplit(url)
    if (not filed and field in AMOUNT_FIELDS
            and (link.hostname or "").endswith(ch.source_host_suffix) and ch.source_path_marker in link.path):
        # Companies House accounts are in pounds, often scaled (thousands), and a tagged number carries no
        # pound sign in its text. A typed figure from there can't be checked, so it is refused whatever
        # it states ("$" included); `filed` is set only by the code that reads the scale itself
        # (save_filed_figures), and it skips this guard alone: every currency check below still runs.
        raise PortfolioError(f"{field}: Companies House accounts are in pounds and may be scaled; a figure "
                             "typed from there cannot be checked. Nothing is converted.")
    scale, seen, unset = _scale_of(f, field, kind, value, quote, note, cfg.sanity)  # `seen`: the quote without its phrase
    code, year, value = _currency_of(f, field, value, seen, note, as_of, cfg)
    # the value must be in its quote, the same check listings use. A derived figure is worked out
    # from reported ones, so its result may sit in the note instead.
    problems = check_quotes({field: value}, {field: seen})
    if problems and kind == "derived" and note:
        problems = check_quotes({field: value}, {field: note})
    if problems:
        raise PortfolioError("Not saved. " + " ".join(problems))
    if unset:
        raise PortfolioError(unset)
    if kind == "derived":
        _check_note(field, value, quote, note)
    full = scaled_amount(value, scale) if scale else None
    if _field_issue(field, _plain_decimal(full) if full is not None else value, cfg.sanity, today):
        raise PortfolioError(f"{field}: \"{value[:80]}\" is not a value Equanta can read for this field. "
                             "Copy the number exactly as the source writes it.")
    if strict_usd and not code and field in AMOUNT_FIELDS:
        # a dollar amount is held to the same strict grammar as any other currency: another country's way
        # of writing a number ("$125.000", "$33,5M", "$1 500 000") must not be read as dollars. After the
        # older checks, so their messages come first. Not for figures saved before this check (see clean_saved).
        _check_format(field, value, seen, note, HOME, cfg.outside.fx)
    out = {"field": field, "value": value, "kind": kind, "quote": quote, "source_url": url,
           "source_title": title, "as_of": as_of, "added": today}
    if note:
        out["note"] = note
    if code:
        out["currency"], out["year"] = code, year
    if scale:
        out["scale"] = scale
    if filed:
        out["filed_by"] = FILED_BY
    return out


def _key(f: dict) -> tuple:
    return (f["field"], f["source_url"], f["as_of"])


def set_outside(data: dict, listing_id: int, figures, today: str, cfg: Config, *, filed: bool = False) -> list[dict]:
    """Save outside figures on a listing. A figure with the same field, source and date replaces
    the earlier one; every other saved figure stays. Returns the figures saved."""
    entry = next((e for e in data["listings"] if e["id"] == listing_id), None)
    if entry is None:
        raise PortfolioError(f"no listing #{listing_id} in the portfolio")
    if not isinstance(figures, list) or not figures:
        raise PortfolioError("give at least one outside figure")
    if len(figures) > cfg.outside.max_figures:
        raise PortfolioError(f"{len(figures)} figures; the limit is {cfg.outside.max_figures} (outside.max_figures)")
    clean = {}
    for f in figures:
        c = _clean_one(f, cfg, today, filed)
        clean[_key(c)] = c  # the same figure twice in one call: the later wins
    kept = [f for f in entry.get("outside", []) if _key(f) not in clean]
    merged = [*kept, *clean.values()]
    if len(merged) > cfg.outside.max_figures:
        raise PortfolioError(f"that would make {len(merged)} saved figures; the limit is "
                             f"{cfg.outside.max_figures} (outside.max_figures)")
    entry["outside"] = merged
    return list(clean.values())


# an old filed figure, saved before the mark existed, is told by the exact shape the code built
_FILED_VALUE = re.compile(r"[0-9,]+(\.[0-9]{2})?")  # the stored value has its pound sign stripped
_FILED_QUOTE = re.compile(r"Turnover (£[0-9,]+(?:\.[0-9]{2})?) \((?:filed in full|filed as [^()]+) with scale -?[0-9]+ "
                          r"and decimals (?:[Ii][Nn][Ff]|-?[0-9]+), period [0-9]{4}-[0-9]{2}-[0-9]{2} to [0-9]{4}-[0-9]{2}-[0-9]{2}\)")


def filed_link(url, cfg: Config) -> bool:
    """True for a link to a Companies House filed document, where accounts are in pounds."""
    ch = cfg.companies_house
    link = urlsplit(url) if isinstance(url, str) else None
    return link is not None and (link.hostname or "").endswith(ch.source_host_suffix) and ch.source_path_marker in link.path


def _old_filed_shape(f: dict, cfg: Config) -> bool:
    quote = f.get("quote")
    m = _FILED_QUOTE.fullmatch(quote) if isinstance(quote, str) else None
    return (f["field"] == "revenue" and f.get("kind") == "reported" and f.get("currency") == "GBP"
            and "scale" not in f and f.get("note") == FILED_NOTE
            and isinstance(f.get("value"), str) and _FILED_VALUE.fullmatch(f["value"]) is not None
            and m is not None and m.group(1) == "£" + f["value"] and filed_link(f["source_url"], cfg))


def is_filed_figure(f, cfg: Config) -> bool:
    """True for an amount saved from a Companies House filed document by save_filed_figures: it carries the
    filed_by mark (and, as the code builds it, is in pounds, unscaled, with a filed-document link), or (saved
    before the mark) it has exactly the shape that code builds. A typed figure with a Companies House link
    is not filed, and a hand-added mark on any other figure does not make it filed."""
    if not isinstance(f, dict) or f.get("field") not in AMOUNT_FIELDS or not isinstance(f.get("source_url"), str):
        return False
    if "filed_by" in f:
        return (f["filed_by"] == FILED_BY and f.get("currency") == "GBP" and "scale" not in f
                and filed_link(f["source_url"], cfg))
    return _old_filed_shape(f, cfg)


UNFETCHED_WARNING = "This figure links to a UK filing but wasn't fetched from it; check the source."


def display_warning(fig: OutsideFigure, cfg: Config) -> str:
    """The plain warning to show beside a saved figure, or "". Display only: scores never change.
    Either its dollar wording fails today's strict check, or it links to a Companies House filing yet
    was typed, not built by code from that filing (saved before typed ones were refused)."""
    if fig.wording_warning:
        return fig.wording_warning
    stored = {"field": fig.field, "kind": fig.saved_kind, "value": fig.value, "quote": fig.quote,
              "source_url": fig.source_url, "note": fig.note,
              **({"currency": fig.currency} if fig.currency else {}), **({"scale": fig.scale} if fig.scale else {}),
              **({"filed_by": fig.filed_by} if fig.filed_by else {})}
    if filed_link(fig.source_url, cfg) and fig.field in AMOUNT_FIELDS and not is_filed_figure(stored, cfg):
        return UNFETCHED_WARNING
    return ""


def clean_saved(figures: list, cfg: Config, today: str) -> None:
    """Hold already-saved figures to the limits new ones meet (used for an uploaded portfolio)."""
    if len(figures) > cfg.outside.max_figures:
        raise PortfolioError("too many outside figures")
    for f in figures:
        # figures saved before the strict dollar check stay uploadable: it is held for new saves only
        _clean_one({k: v for k, v in f.items() if k != "added"}, cfg, today, strict_usd=False)


def _saved_currency_ok(f: dict) -> bool:
    # an old figure has neither part and is US dollars; a converted one has both, on an amount field
    cur, year = f.get("currency"), f.get("year")
    if cur is None and year is None:
        return True
    return (isinstance(cur, str) and isinstance(year, str) and CODE.fullmatch(cur) is not None and cur != HOME
            and YEAR.fullmatch(year) is not None and f["field"] in AMOUNT_FIELDS)


def _saved_scale_ok(f: dict) -> bool:
    # an old figure has no scale; a scaled one names it exactly, on an amount field
    # (a lettered value like "$1.8M" cannot be scaled, so a hand-edited file with one is refused)
    return "scale" not in f or (f["scale"] in SCALE_POWER and f["field"] in AMOUNT_FIELDS
                                and PLAIN_NUMBER.fullmatch(_strip_markers(f["value"])) is not None)


def check_outside(obj, where: str = "") -> None:
    """Check the shape of a listing's saved figures. Missing is fine. A saved file may be hand-edited."""
    bad = PortfolioError("portfolio file has unexpected outside figures")
    if not isinstance(obj, list):
        raise bad
    for f in obj:
        if not (
            isinstance(f, dict)
            and set(f) <= set(STORED_KEYS)
            and f.get("field") in OUTSIDE_FIELDS
            and f.get("kind") in KINDS
            and f["kind"] in ALLOWED_KINDS[f["field"]]
            and all(isinstance(f.get(k), str) for k in ("value", "quote", "source_title", "as_of", "added"))
            and isinstance(f.get("note", ""), str)
            and isinstance(f.get("source_url"), str)
            and safe_url(f["source_url"])
            and AS_OF.fullmatch(f["as_of"])
            and _saved_currency_ok(f)
            and _saved_scale_ok(f)
            and f.get("filed_by", FILED_BY) == FILED_BY
            and ("filed_by" not in f or f["field"] in AMOUNT_FIELDS)
        ):
            raise bad
        try:
            _date(f["as_of"])
        except ValueError:
            raise bad from None


# --- reading them back, and filling blanks ---

WORDING_WARNING = "This figure's wording isn't a clear dollar amount; check the source."


def wording_warning(f: dict, o: OutsideSettings) -> str:
    """The warning for a saved dollar figure whose wording fails today's strict check, else "". Old figures
    still load, upload and score as before (clean_saved stays lenient); this only tells the reader."""
    if f.get("currency") or f.get("field") not in AMOUNT_FIELDS:
        return ""
    quote, scale = f.get("quote", ""), f.get("scale", "")
    if scale:  # the scale words are not part of the amount, as when a new figure is checked
        phrases = scale_phrases(quote)
        for s, e in sorted((w for p in phrases[:1] for w in p.words), reverse=True):
            quote = quote[:s] + " " + quote[e:]
        quote = " ".join(quote.split())
    try:
        _check_format(f["field"], f["value"], quote, f.get("note", ""), HOME, o.fx)
    except (PortfolioError, TypeError):
        return WORDING_WARNING
    return ""


def _read(f: dict, today: str, o: OutsideSettings) -> OutsideFigure:
    stale = is_stale(f["as_of"], today, o)
    kind, fx = f["kind"], {}
    code, year = f.get("currency", ""), f.get("year", "")
    scale = f.get("scale", "")
    full = scaled_amount(f["value"], scale) if scale else None
    if scale:
        fx = {"scale": scale, "scaled_text": scale_label(f["value"], scale)}
        if full is None:
            fx["fx_problem"] = "Its scale could not be applied to its value."
        elif not code:
            fx["full_value"] = _plain_decimal(full)
    if code:
        # a converted figure is worked out by Equanta, so it is never better than derived
        kind = KINDS[max(KINDS.index(kind), KINDS.index("derived"))]
        rate = Rate(code, year, o.fx)
        amount = (float(full) if full is not None else None) if scale else to_number(f["value"])
        shown = original_amount(code, f["value"])
        fx = {**fx, "currency": code, "fx_year": year, "amount": scale_label(shown, scale) if scale else shown,
              "rate_text": rate.text, "rate_source": rate.source,
              "fx_problem": rate.problem or fx.get("fx_problem", "")}
        if not fx["fx_problem"] and amount is not None:
            usd = amount * rate.usd_per_unit  # full precision; only the display is rounded
            fx.update(usd=usd, usd_value=repr(usd))
    return OutsideFigure(
        f["field"], f["value"], kind, counted_kind(kind, stale), stale, f["quote"],
        f["source_url"], f["source_title"], f["as_of"], f.get("added", ""), f.get("note", ""),
        wording_warning=wording_warning(f, o), saved_kind=f["kind"], filed_by=f.get("filed_by", ""), **fx)


def _order(fig: OutsideFigure) -> tuple:
    # best counted kind first, then the newest as_of (the caller has put the newest saved first)
    return (KINDS.index(fig.eff_kind), -_date(fig.as_of).toordinal())


def apply(fields: dict[str, str], figures: list[dict], listing: Listing, sanity: Sanity, today: str,
          o: OutsideSettings) -> Listing:
    """The listing with its blank or invalid fields filled from outside figures, parsed the same way
    as listing text. A field the listing filled itself is never touched. Every saved figure is
    attached to the listing, with `used` set on the ones that filled a blank."""
    today = today or datetime.date.today().isoformat()
    figs = [_read(f, today, o) for f in figures]
    figs = [replace(f, unreadable=bool(f.fx_problem) or _field_issue(f.field, f.parse_value, sanity, today))
            for f in figs]
    newest_saved = sorted(figs, key=lambda f: f.added, reverse=True)  # the tie-break for _order
    row = dict(fields)
    chosen: dict[str, OutsideFigure] = {}
    for target in FILLABLE:
        if getattr(listing, target) is not None:
            continue  # the listing's own value always wins
        for fig in sorted((f for f in newest_saved if f.target == target and not f.unreadable), key=_order):
            row[fig.field] = fig.parse_value
            chosen[target] = fig
            break
    if chosen:
        listing = parse_row(listing.row, row, sanity, today)
    listing.outside = [replace(f, used=True) if chosen.get(f.target) is f else f for f in figs]
    return listing


CANT_READ = "Can't be read"
CANT_READ_WHY = "Equanta could not read this saved value, so it was not used."
NOT_USED_WHY = "Not used: the listing has its own figure, or a better outside one does."


def why_not_used(fig: OutsideFigure) -> str:
    """Why a figure did not fill a blank, in plain words."""
    if fig.fx_problem:
        return f"{CANT_READ}. {fig.fx_problem} It was not used."
    return f"{CANT_READ}. {CANT_READ_WHY}" if fig.unreadable else NOT_USED_WHY


# --- plain words for the flags ---

def weak_flag(fig: OutsideFigure) -> str:
    """The red flag for a used estimate or benchmark, e.g. "Revenue is an estimate (ZoomInfo), check it"."""
    article = "an" if fig.eff_kind[0] in "aeiou" else "a"
    old = f", {OLD_FIGURE}" if fig.stale else ""
    return f"{label(fig.target)} is {article} {fig.eff_kind} ({fig.source_title}{old}), check it"


CAPPED_FIELDS = ("asking_price", "revenue", "sde")


def cap_figures(listing: Listing) -> list[OutsideFigure]:
    """Used estimates or benchmarks standing in for the price, revenue or SDE."""
    return [f for f in listing.weak_outside if f.target in CAPPED_FIELDS]
