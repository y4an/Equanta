# Screenr

Screens small-business listings from a CSV. It writes a ranked shortlist and a one-page memo for each listing, and each memo lists the red flags to verify.

**Screening only, not financial advice.** Verify tax returns, bank statements, and quality of earnings with a lawyer and accountant before any purchase.

## Install

Needs [uv](https://docs.astral.sh/uv/). uv fetches Python 3.12 if you don't have it.

```sh
cd screenr
uv sync
```

## Run

```sh
uv run screenr fixtures/sample_listings.csv
```

This writes to `output/`:

- `ranked.md`: the shortlist table, where each name links to its memo.
- `01-<name>.md`, `02-<name>.md`, ...: one memo per listing, numbered by rank.

Options:

```sh
uv run screenr my_listings.csv --config my_config.toml --out results/
```

Each run deletes the old memo files in the output folder, meaning files named like `NN-something.md`. Other files are left alone.

Exit codes: `0` ok, `1` empty CSV (nothing written), `2` bad input (file not found, missing columns, or bad config).

## Input CSV

| Column | Required | Notes |
|---|---|---|
| name | yes | |
| asking_price | yes | `600000` or `"$600,000"` |
| revenue | yes | annual |
| sde | yes | seller's discretionary earnings; can be negative |
| industry | yes | matched against the table in `config.toml` |
| years_in_business | yes | |
| reason_for_sale | yes | |
| seller_financing_pct | no | `10%`, `10` or `0.10` all mean 10% of asking price; blank means none |

Missing or invalid values are flagged, never silently dropped. Rows with data issues are still scored and get memos, but they rank below clean rows and are marked ⚠. Shorthand like `$1.1M` counts as invalid, so write the full number.

## Settings

All assumptions live in `config.toml`:

- **Loan terms:** down payment, interest rate (`0.10` is a placeholder; check current rates), term, manager salary and DSCR threshold.
- **Weights:** they must add up to 1.0.
- **Score cutoffs:** where each sub-score hits 100 and 0.
- **Industry table:** an editable score for each industry. Industries not listed score 50.

## How a listing is scored

Metrics:

- multiple = asking_price / sde
- price_to_revenue = asking_price / revenue
- cash_flow_for_debt = sde − manager_salary
- loan = asking_price × (1 − down_payment) − seller_financing
- monthly_payment = standard amortization; annual_debt_service = monthly × 12
- dscr = cash_flow_for_debt / annual_debt_service (bank loan only)

Score (0–100):

| Part | Weight | Scoring |
|---|---:|---|
| Multiple | 30% | ≤2.0x → 100, ≥6.0x → 0, linear between |
| DSCR | 30% | ≥2.0 → 100, ≤1.0 → 0, linear between; no bank debt → 100 |
| Industry fit | 15% | lookup table, unknown → 50 |
| Risk flags | 15% | −33.3 per flag: SDE over 50% of revenue, under 3 years in business, no reason for sale |
| Data completeness | 10% | share of the 8 fields that are present and valid |

If SDE is over 50% of revenue, the total is capped at 50, because inflated SDE makes the multiple and DSCR look too good. Capped scores show a `*` in the table. Set `suspect_sde_cap = 100` to turn this off.

## Tests

```sh
uv run pytest -q                                   # all
uv run pytest tests/test_formulas.py -q            # one file
uv run pytest tests/test_formulas.py::test_worked_example_dscr -q   # one test
```

## Sample data

`fixtures/sample_listings.csv` has 10 made-up listings, and 3 of them have messy or missing fields. They exist only for demos and tests.
