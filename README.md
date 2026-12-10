# Equanta

Screens small-business listings from a CSV. It writes a ranked shortlist and a one-page memo for each listing, and each memo lists the red flags to verify.

**Not financial advice.** Screening only. Verify tax returns, bank statements, and quality of earnings with a lawyer and accountant before any purchase.

## Install

Needs [uv](https://docs.astral.sh/uv/). uv fetches Python 3.12 if you don't have it.

```sh
git clone https://github.com/y4an/Equanta.git
cd Equanta
uv sync
```

Equanta reads `config.toml` from the folder you run it in, else the one that ships with it; pass `--config` to use another file.

## Run

```sh
uv run equanta fixtures/sample_listings.csv
```

This writes to `output/`:

- `ranked.md`: the shortlist table (score, verdict, multiple, price/revenue, DSCR, red flags), where each name links to its memo. A CSV run shows one score, On paper (see How a listing is scored).
- `01-<name>.md`, `02-<name>.md`, ...: one memo per listing, numbered by rank.

Options:

```sh
uv run equanta my_listings.csv --config my_config.toml --out results/
```

Each run deletes the old memo files in the output folder: files named like `NN-something.md` that Equanta wrote (they contain its disclaimer). Your own files are left alone, even if they're named like a memo.

Exit codes: `0` ok, `1` no listings: an empty file, or a header with no rows (nothing written), `2` bad input (file not found, missing columns, or bad config).

## Portfolio: save listings across runs

Instead of one CSV per run, you can keep every listing you find in one private portfolio and see them all ranked together.

```sh
uv run equanta add --name "Harbor Pest Control" --asking-price '$1.1M' --revenue "2.4 million" \
  --sde 380k --industry "pest control" --years 14 --reason "Retiring" --seller-financing 10% \
  --source "https://example.com/listing/123" \
  --quote "sde=Seller's Discretionary Earnings: $380,000"
uv run equanta import my_listings.csv     # save every row of a CSV
uv run equanta list                       # ranked portfolio, with IDs
uv run equanta status 3 contacted --note "Called the broker"   # your own tracking
uv run equanta status 3 --next "Send the NDA" --due 2026-12-20   # your next step and when it is due
uv run equanta gone 3                     # listing #3 is no longer for sale (--undo clears it)
uv run equanta clear 3 revenue sde        # empty saved fields on listing #3 (old text stays in its history)
uv run equanta remove 3                   # remove listing #3 (archived, not deleted)
uv run equanta restore 3                  # undo a removal
uv run equanta list --removed             # see what you've removed
uv run equanta open                       # your portfolio in the browser, with Remove and Undo buttons
uv run equanta report                     # write ranked.md + memos
uv run equanta export                     # the ranked portfolio as a CSV for Excel or Sheets
uv run equanta profile --cash 150000      # the cash you can put in (kept in your own portfolio only); --clear removes it
```

- Removing a listing archives it with its status, note, research and ratings. Its ID is never reused, and `restore` brings it back.
- `equanta open` serves your portfolio on this computer only (127.0.0.1, a random port). Open the page with the link `equanta open` prints; the link works once, then your browser keeps a session cookie until you close it, so other programs on the computer can't read the page. Remove asks you to confirm after a short countdown, and the Removed section at the bottom has an Undo button. The static `equanta report` page stays script-free.
- The portfolio lives in `~/Equanta/` by default (`portfolio.dir` in `config.toml`, or `--dir`). It's outside the project folder, and only you can read it.
- Equanta saves the listing's **text as written**, never computed numbers. Every command re-reads and rescores, so changing `config.toml` rescores the whole portfolio automatically.
- `--quote FIELD=TEXT` records the exact listing text a value came from. The memo shows it next to the value, so you can check it. A quote for a number must contain that number, or nothing is saved (exit 2); numbers without a quote still save.
- Any field you leave out is saved as missing and flagged, like a blank CSV cell.
- Exactly the same details can't be added twice. Importing a CSV again skips rows already saved.
- **Spotting changes.** Run `add` again with a link that's already saved and Equanta updates that listing instead of adding a copy. It replaces the details and quotes, keeps your status, note, research and ratings, and records what changed (the old and new text) in the listing's history. With `equanta add --source URL`, any detail flag you leave out keeps its saved value. If nothing changed it says so and records nothing. The connector does the same when Claude re-adds a saved link.
- **Badges.** `list`, the page and the memos mark what moved: **New** (saved recently), **Price down N%** or **Price up N%** (the asking price changed recently), **Changed** (another detail changed recently) and **No longer listed**. "Recently" is `changes.recent_days` in `config.toml` (7 days). A no-longer-listed row fades like a passed one and keeps its rank. Each memo has a `## Changes` section with every change in plain words. Changes never affect the score.
- `clear ID FIELD [FIELD ...]` empties saved fields on purpose, because a blank in a re-add keeps the saved value. Field names are `name`, `asking_price`, `revenue`, `sde`, `industry`, `years_in_business`, `reason_for_sale`, `seller_financing_pct`, `established_year`, `lease_years_remaining` and `owner_hours_per_week`. The old text and its quote go into the listing's history ("revenue cleared (was $1.2M)"), and the listing is flagged as missing that field, so its score usually drops. The exception is `seller_financing_pct`: a blank there is valid and means no seller note (0%), so clearing it adds no flag, makes the bank loan bigger and changes the debt coverage and cash return, and the score can even go up. Clearing `established_year` also adds no flag (it is optional), but years in business then stops coming from it. Clearing `lease_years_remaining` or `owner_hours_per_week` adds no flag either. Status, note, research and ratings stay. A field that is already blank is left alone and nothing is written. Adding the link again with the field filled puts it back as a normal change.
- `gone` marks a saved listing as no longer for sale (it keeps its rank and its history). Adding its link again clears the mark, or run `equanta gone 3 --undo`.
- `profile` keeps the cash you can put into a deal: `profile --cash N` saves it, `profile --clear` removes it, `profile` shows it. It lives only in your own portfolio. Each listing's "Can you afford it?" panel uses it to show what your cash covers; memos, the CSV export, saved pages and the public sample never show it.
- `status` keeps your own progress on a listing, through eight stages in this order: `new` (the default), `contacted`, `nda` (under NDA), `cim` (CIM received), `loi` (LOI sent), `diligence` (in diligence), `closed` (bought) and `passed`. Give the stage after the ID, for example `uv run equanta status 3 loi`. `--note "..."` saves a note (`--note ""` clears it).
- `--next "TEXT"` saves your next step in one line (`--next ""` clears it), and `--due YYYY-MM-DD` saves when it is due (`--due ""` clears the date). `--clear-next` clears both, and it can't be combined with `--next` or `--due`. The Next up panel on the signed-in dashboard lists active deals whose next step is overdue or due within 7 days (`due_soon_days` in `config.toml`), oldest first.
- Your stage, note and next step show in `list`, the memos and the page. None of them changes the score or the rank.
- `report` writes to `~/Equanta/output/`, including `portfolio.html`: a page ranking every saved business, with each score explained. It works offline and runs no scripts. Open the link `report` prints.
- `export` writes one CSV row per saved listing, in the same order as `list` (removed listings are left out; no-longer-listed ones stay). It goes to `<folder>/equanta-portfolio-YYYY-MM-DD.csv`; `--out FILE` picks another file and `--out -` prints it. Columns: rank, id, name, verdict, full_picture, on_paper, data_issues (yes/no), asking_price, revenue, sde, industry, years_in_business, multiple, price_to_revenue, dscr, cash_return, max_price_earnings (the highest price the earnings support under SBA 7(a) rules), lender_view_sde (the earnings a lender would count after your add-backs; empty with none), red_flags (a count), status, gone (yes/no), note, next_action, next_action_due, link, date_added, figures_from and dossier. Your cash is never in the file. Numbers are plain (no `$` or commas), and an n/a is an empty cell. Scores and ratios are rounded as set in `[export]` in `config.toml` (1 and 2 decimals); money is never rounded. Files and downloads start with a UTF-8 byte order mark so Excel shows accents right; `--out -` prints without it. Text that starts with `=`, `+`, `-`, `@`, a tab, a return or a new line (also after spaces) gets a leading `'`, so a spreadsheet never runs it as a formula. On the website, the portfolio page has a Download CSV link with the same file.
- Only `http://` or `https://` links are accepted as a source. Tracking parameters such as `utm_*` (also `gclid`, `fbclid`, `mc_cid`, `mc_eid`, `_hsenc`, `_hsmi` and `mkt_tok`) and the `#part` are removed from saved links, so a link from an alert email matches the listing you already saved. Listing text is escaped in the memos, so it can't create links or HTML.
- If another user can open the portfolio folder, Equanta warns you but doesn't change it. A folder Equanta creates is private.
- A CSV file named like a command (`list`, `add`, ...) needs a path: `equanta ./list`.

Exit codes: `0` ok, `1` empty portfolio for `report` or `export` (nothing written), `2` bad input (duplicate, unknown ID (also for `gone` and `clear`), unknown stage, unknown `clear` field, bad `--quote`, `--clear-next` combined with `--next` or `--due`, unreadable portfolio file). A portfolio file that can't be read is never overwritten.

## Connector: use Equanta from Claude

Equanta can run as a local MCP connector, so Claude Code or Claude Desktop can add listings and show your portfolio for you. It runs on your computer only, with no server and no account.

```sh
uv sync --extra mcp
uv run equanta-mcp --config /full/path/to/config.toml
```

To add it to Claude Code (run from the project folder):

```sh
claude mcp add equanta -- uv run --directory "$PWD" --extra mcp equanta-mcp --config "$PWD/config.toml"
```

Tools: `add_listing` (fields include the optional `established_year`, `lease_years_remaining` and `owner_hours_per_week`), `show_portfolio`, `get_memo`, `set_listing_status` (stage, note and next step), `save_research`, `save_dossier`, `save_ratings`, `save_outside_figures`, `save_addbacks`, `clear_addbacks`, `mark_listing_gone`, `clear_listing_fields`, `remove_listing`, `restore_listing`, `write_portfolio_page`, `uk_company_accounts`, `save_uk_company_figures`, `list_queue`, `read_queue_item` and `remove_queue_item`.

**Re-checking.** Calling `add_listing` with a link that's already saved updates that listing (price drops show as "Price down 12%") or replies "No changes since <date>". `mark_listing_gone` marks a saved listing as no longer for sale. A link you removed counts as new: adding it again makes a fresh listing (restore the old one instead if you want its history).

**Research.** Claude can look into a listing's market, claims, comparable sales and risks, and save what it finds with `save_research`. Every finding needs a source link. Equanta checks it, stores it with the listing, and shows it on the page and in the memo, marked as background. Each finding can be marked `good`, `concern` or `info`; good and concern findings show up in the listing's "At a glance" lists. Research never changes the On paper score, and Equanta itself still makes no network calls.

**Buyer's dossier.** After a deep dive Claude can save a fuller write-up with `save_dossier`: a one-screen verdict (would you buy it, at what price, the three things that decide it), then up to seven sections (country, competitors, market, valuation, risks, questions, gaps) and three tables. Every point carries its sources and a label (Reported, Our math, Estimate, Benchmark, Assumption); our own working must be shown. Personal data is refused. It shows on the listing page (each section folded), in the memo and in the CSV export. It is desk research from public sources, never verified with the seller, and it never changes a score, a rank or a red flag.

**Contact the broker.** Each listing page, and its memo, has a short first message and a call script built only from the listing's own data and the screening checks, with a Mark as Contacted button. You copy the text or open it in your own email app; Equanta never sends anything, and the kit never changes a score.

**Ratings.** Claude can rate four buyer factors with `save_ratings`: hands-off, risk exposure, revenue durability and whether the listing's claims hold up. Each rating is 0–100 with a one-line reason and must cite the listing's own link or a saved research source; Equanta refuses anything else. Ratings feed the Full picture score only. Limits are in `[research]` in `config.toml`.

**Numbers must be backed by the listing's own words.** `add_listing` takes a quote for every number, the exact listing text it came from, and refuses any number that doesn't appear in its quote. A misread, converted or estimated value is never saved; a value the listing doesn't state is left blank and flagged. Claude reads the page; Equanta does all the math. If the listing states a founding year ("Established: 2012"), Claude copies the year exactly into `established_year` with its quote; Equanta works out the years in business from it, only when the listing gives no years of its own.

The check also requires the same sign (a loss stays a loss) and a written percentage for seller financing. One limit remains: a number can appear in the quote but mean something else, so each memo shows the quotes for you to check.

## UK company accounts (Companies House)

For a UK company, Equanta can read the accounts it filed at Companies House. It is free and runs on your Mac only; the website never calls it. It needs a free API key.

1. Get a key at https://developer.company-information.service.gov.uk (register, create an application, choose a REST key).
2. Save it once: `uv run equanta uk-accounts --set-key`. You are asked for it with nothing shown on screen, and it goes in the macOS Keychain, never in a file.
3. Look a company up: `uv run equanta uk-accounts 01234567` (or a company name, which lists matching companies and their numbers). Claude can do the same with the `uk_company_accounts` tool.

You get the latest accounts' turnover, profit and net assets, each with the exact filed text, the tag, the period and a link to the filed document. Many small companies file without a profit and loss account; then only what was filed (usually net assets) is shown and the answer says turnover and profit were not filed. Nothing is saved and no score changes. Figures are in pounds as filed and are never converted; saved outside figures take US dollars only for now, and a figure from a Companies House document without a `$` is refused. Companies House data is public under the Open Government Licence v3.0. Limits, hosts and tag names are in `[companies_house]` in `config.toml`. Officers and owners are never looked up.

## Online: keep your portfolio on your site

If you have your own Equanta site, your portfolio can live there instead of in `~/Equanta/`. The portfolio lives on your private site. Your local `portfolio.json` stays as it was when you uploaded it. Each time this Mac reads the online portfolio it saves the latest copy in `online-backup.json` in the same folder, and keeps the one before it in `online-backup.prev.json`. (If the site ever answers with no listings, the backup is not replaced.) Scores are worked out the same way, from the saved listing text and your current settings.

The site runs without an Anthropic key. Leave `ANTHROPIC_API_KEY` unset (or empty) and screening on the site is off: the site says so, and you screen on your Mac with Claude (the Equanta connector, see above) instead. Everything else works the same. A key that is set but malformed stops the site from starting.

Connect this Mac once:

```sh
uv run equanta login --site <address> [--dir <folder>]
```

This opens the site's Connect this Mac page. Approve there once. Equanta checks the key with the site, then stores it in the macOS Keychain, one entry per site and folder. It is never written to a file or your shell history. Like any Keychain item made by the `security` tool, other programs running as you can read it without a prompt. If the login fails or is cancelled, the previous connection stays as it was.

Copy your local portfolio up, one time:

```sh
uv run equanta upload
```

Upload needs a connection and refuses an empty local portfolio. The site takes it into an empty online portfolio. Your local file is left as it is, so keep it as a backup.

While connected, these commands use the site: `list`, `status`, `gone`, `clear`, `remove`, `restore` and `open` (which opens your portfolio on the site). `add`, `import`, `report` and `export` are not available. Add listings with the Claude connector (or the Chrome extension, which needs screening on the site; see above), and see the report on the site; the portfolio page there has Download CSV. `list --removed` also points you to the site.

Disconnect:

```sh
uv run equanta logout
```

This removes this folder's key and connection. The Mac goes back to the local file, and the online portfolio is not changed. To switch the key off, revoke it in Settings on the site. Logout leaves `online-backup.json` and `online-backup.prev.json` in the folder; they hold your listing data, so delete them if you don't want them.

**Deleting online data.** Settings has two buttons. *Delete all data* empties your online portfolio only; your account, keys and sign-in stay. *Delete my account* (type `delete my account` to confirm) removes your portfolio, every key (including revoked ones), your usage counts and your sign-in user from Supabase, then signs you out. It deletes the data first and the sign-in user last, so if something fails you see "Please try again" and can repeat it safely. It never touches your Mac's `~/Equanta` folder (those are your own files; delete the folder yourself) or the early-access list (use the unsubscribe link for that). Approved Connect-this-Mac links are kept only as a digest of a random state, which can't be traced to a user; they expire after the login wait and are removed on a later approval, so they are not part of the deletion.

**Do not rotate `EQUANTA_SECRET` without a migration.** Besides signing cookies, the secret makes the unsubscribe key in every early-access email (an HMAC of the address). When someone unsubscribes, their row is deleted and only that key (no address) goes on the `do_not_email` table, so they are never mailed or added back. A new secret changes every key, so that table would stop matching and unsubscribed people could sign up again. Each unsubscribe link also carries a tag made with the secret, so after a rotation every link already mailed would stop working, and moving the table would not fix that. Once any email has gone out, do not rotate.

**Deploy on Vercel.** Deploy only by importing the GitHub repo as a new Vercel project (the free Hobby plan works). Never run the `vercel` CLI from a working folder. Vercel finds the root `app.py` by itself, so leave the build command empty, and set the environment variables listed at the top of `src/equanta/web/live.py` (`SUPABASE_URL`, `EQUANTA_SECRET` and so on).
**Weekly email (optional).** An account can turn on a short weekly email about its own portfolio in Settings (off until it does). `vercel.json` runs it daily at 13:00 UTC: Monday's run sends the week's email, and a send that failed is retried the next day, inside the same week. It needs the two tables at the end of `src/equanta/web/schema.sql`, and two more variables: `RESEND_API_KEY` (the mail provider's key; without it the run says "not configured" and sends nothing) and `CRON_SECRET` (the scheduler's secret; without it `/api/digest/run` answers 401 to everyone). The email goes only to the address the account signs in with.
The `anthropic` package is only needed once `ANTHROPIC_API_KEY` is set. Adding the key later also means adding the package to the install (exact step to be decided then). Until then visitors see "The site is not set up yet."

**Chrome extension.** In Chrome, open `chrome://extensions`, turn on Developer mode, click Load unpacked and choose `src/equanta/web/extension`. Open the extension's Options, enter your site address and a personal key (create one in the site's Settings), then save. Chrome asks permission to reach that site. On a listing page, click the Equanta icon and press **Screen this page** (needs screening on the site; see above). It reads only the active tab, and only when you click.

**Send to Equanta.** When the site has no reader key, the extension shows **Send to Equanta** instead of Screen. It saves the page's link, title and text to a queue in your own portfolio (nothing is screened on the site). Where the site does screen, **Send to queue instead** sits under the Screen button. The dashboard lists the waiting pages under "Waiting for Claude", with Open and Remove for each; the page text is never shown there. On your Mac, ask Claude: "Screen my Equanta queue." It reads each saved page, adds the listing and takes the page off the queue. A link sent again replaces its saved copy. How many pages wait, and how much of each page is kept, are the `[queue]` settings in `config.toml`. A queue is part of your portfolio file, so an older site or Mac keeps it safe but does not show it.

## Input CSV

| Column | Required | Notes |
|---|---|---|
| name | yes | |
| asking_price | yes | `600000`, `"$600,000"`, `600k` or `$0.6M` |
| revenue | yes | annual |
| sde | yes | seller's discretionary earnings; can be negative |
| industry | yes | matched against the table in `config.toml` |
| years_in_business | yes | |
| reason_for_sale | yes | |
| seller_financing_pct | no | `10%`, `10` or `0.10` all mean 10% of asking price; blank means none |
| established_year | no | the founding year the listing states, e.g. `2012` ("Established: 2012"). When `years_in_business` is blank or invalid, Equanta works out years in business as this year minus the founding year, and the memo says so. A stated `years_in_business` always wins; an unreadable one is still flagged (and not counted complete) even though the year is used. The year must be exactly four digits. A year before `min_established_year` in `[sanity]` (default 1800) or in the future is flagged and not used. Copy the year exactly as written; Equanta does the math. It is not a ninth scored field |
| lease_years_remaining | no | the years left on the lease, only if the listing states a number ("7 years remaining on the lease"). Used only by the memo's "Diligence to plan for" section: it warns when the lease is shorter than the loan term. It is not scored, never adds a flag or a data issue, and a blank or unreadable value just means "not stated" |
| owner_hours_per_week | no | the hours a week the owner works in the business, only if the listing states a number ("owner works 40 hours a week"). Used only by "Diligence to plan for": it warns about the cost of replacing a working owner from `owner_hours_min` in `[diligence]`. Not scored, no flag, no data issue |

Missing or invalid values are flagged, never silently dropped. Rows with data issues are still scored and get memos, but they rank below clean rows and are marked ⚠.

## Settings

Every number the tool uses lives in `config.toml`. Nothing is hardcoded. Researched defaults have their source in a comment; values marked `ASSUMPTION` have no source yet and should be checked.

| Section | What it controls |
|---|---|
| `[assumptions]` | Down payment, loan term, DSCR red-flag threshold |
| `[loan_rate]` | `fixed` rate, or `prime_plus`: prime + a spread for each loan-size tier (defaults are the SBA 7(a) maximums) |
| `[seller_note]` | Seller note rate, term, standby years, and whether its payments count in DSCR |
| `[manager_salary]` | `fixed`, or `scaled`: a percent of revenue with a min and max |
| `[weights]` | How much each On paper part counts. They must add up to 1.0 |
| `[factors]` | How Full picture weighs On paper and each rated factor (add up to 1.0), the score for an unrated factor, and the longest reason |
| `[glance]` | Which sub-scores count as a plus or a concern in "At a glance", and how many points each list shows |
| `[scoring]` | Where each sub-score hits 100 and 0, risk-flag limits, and the suspect-SDE cap |
| `[sanity]` | Limits for numbers that look like typos, and the earliest founding year believed (`min_established_year`) |
| `[portfolio]` | `dir`: where saved listings and their reports live (default `~/Equanta`). `note_max_chars`: the longest note per listing |
| `[changes]` | `recent_days`: how long a New or changed badge shows (default 7) |
| `[verdict]` | The cut-offs for the action labels: Strong on paper, Worth a call, Keep watching (75, 60, 45) |
| `[stress]` | The earnings stress test: the "If earnings are lower" haircuts and the cushion that counts as a plus or a concern (display only) |
| `[sba]` | The SBA 7(a) rules behind the "SBA 7(a) notes" (display only, with their source and check date) |
| `[pipeline]` | Limits for your next step and due date, and how many stage changes are kept |
| `[afford]`, `[criteria]`, `[addbacks]` | Limits for the "Can you afford it?" panel, the "What you're looking for" wishes, and the add-backs you can enter (they inform and never change a score) |
| `[queue]`, `[outreach]`, `[dossier]`, `[outside]`, `[fx]`, `[companies_house]` | Limits for the extension queue, the broker message, the buyer's dossier, outside figures (and the exchange rates used for them), and the Companies House lookup |
| `[export]` | Decimals in the CSV export |
| `[research]` | limits on saved research: text length, findings per run, sources per finding, researchers per deep dive |
| `[industries.<name>]` | `fit` (your view, 0–100), plus an optional `multiple_median` (with `multiple_basis`, "median" or "average", required beside it) and `sde_margin_typical` from sale comps |
| `[diligence]` | The "Diligence to plan for" section in each memo and listing page (display only, never a score or red flag): `lease_cover_ratio` (warn when the lease has fewer years left than the loan term × this) and `owner_hours_min` (warn when the owner works at least this many hours a week). A quality of earnings review is warned for from `[sba].qoe_price_threshold`, the margin limit and rejected add-backs |

Check `prime_rate` often; rates change. When you update it, update `prime_checked` too; every memo prints that date and the other assumptions it used.

## How a listing is scored

Metrics:

- multiple = asking_price / sde
- price_to_revenue = asking_price / revenue
- manager_salary = fixed, or a percent of revenue clamped to [min, max]
- cash_flow_for_debt = sde − manager_salary
- loan = asking_price × (1 − down_payment) − seller_financing
- bank rate = fixed, or prime + spread for the loan size
- debt service = standard amortization × 12, for the bank loan and the seller note
- dscr = cash_flow_for_debt / (bank + seller note debt service). The memo also shows bank-only DSCR, which applies while the seller note is on standby.
- cash_return = (cash_flow_for_debt − bank debt service − seller note debt service) / (asking_price × down_payment). With no debt at all, cash_flow_for_debt / asking_price. With no down payment it's n/a.

Every listing gets two scores, weighted for one buyer: a fund that wants a high return, low risk, a below-market price and as little involvement as possible.

**On paper (0–100)**, from the listing's own numbers only:

| Part | Weight | Scoring |
|---|---:|---|
| Price vs market | 25% | The multiple, linear. With an industry benchmark (a median or an average, as marked): 100 at 0.75 × it, 0 at 1.75 × it. Otherwise 100 at ≤2.0x, 0 at ≥6.0x |
| Cash return | 25% | ≥40% a year → 100, ≤10% → 0, linear between |
| Debt safety | 25% | DSCR ≥2.0 → 100, ≤1.0 → 0, linear between; no debt → 100 |
| Risk flags | 15% | −33.3 per flag: SDE margin too high for the industry, under 3 years in business, no reason for sale |
| Data completeness | 10% | Share of the 8 fields that are present and valid |

**Full picture (0–100)**, saved listings only: On paper × 50%, plus hands-off 15%, risk exposure 15%, revenue durability 10%, claims hold up 5% (each rated by Claude from cited evidence; unrated counts as 40) and industry fit 5% (your `fit` score; unknown industries → 50). The portfolio ranks by Full picture, then On paper. A CSV run has On paper only.

Each listing and memo opens with **At a glance**: what's working in its favour and what's worth checking, in plain sentences.

**Verdicts.** Every listing also gets one action label, shown wherever its score is shown: **Strong on paper** (strong on every count; competition likely), **Worth a call** (promising, a few things to check first), **Keep watching** (mixed; wait for more data or a price drop) or **Likely a pass** (weak numbers or serious red flags). It follows the Full picture score (On paper for a CSV row) against the `[verdict]` cut-offs in `config.toml` (75, 60 and 45). Strong on paper also needs a clean listing that isn't capped, DSCR at or above the threshold, and, for a saved listing, at least 3 of the 4 factors rated. A listing with data issues never goes above Keep watching. It is screening only, not financial advice.

If the SDE margin is too high (over 1.75 × the industry's typical margin, or over 50% when there's no benchmark), both scores are capped at 50. Inflated SDE makes the multiple and DSCR look too good. Capped scores show a `*` in the table. Set `suspect_sde_cap = 100` to turn this off.

Sanity checks add red flags, but no points, for numbers that look wrong: SDE above revenue, a price under 0.5x or over 10x SDE, a price over 3x revenue, and an absurd number of years.

## Tests

```sh
uv run pytest -q                                   # all
uv run pytest tests/test_formulas.py -q            # one file
uv run pytest tests/test_formulas.py::test_worked_example_dscr -q   # one test
```

## Sample data

`fixtures/sample_listings.csv` has 10 made-up listings, and 3 of them have messy or missing fields. They exist only for demos and tests.
