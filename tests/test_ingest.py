from pathlib import Path

import pytest

from screenr.ingest import EmptyCSVError, MissingColumnsError, read_listings

ROOT = Path(__file__).resolve().parents[1]
HEADER = "name,asking_price,revenue,sde,industry,years_in_business,reason_for_sale,seller_financing_pct\n"


def write(tmp_path, text):
    p = tmp_path / "in.csv"
    p.write_text(text)
    return p


def issues(listing):
    return {(i.field, i.message) for i in listing.issues}


def test_clean_row_parses():
    rows = read_listings(ROOT / "fixtures" / "sample_listings.csv")
    a = rows[0]
    assert (a.asking_price, a.revenue, a.sde) == (600_000, 1_500_000, 200_000)
    assert a.seller_financing_pct == pytest.approx(0.10)
    assert a.issues == []
    assert a.row == 2


def test_fixture_has_ten_rows_and_three_messy():
    rows = read_listings(ROOT / "fixtures" / "sample_listings.csv")
    assert len(rows) == 10
    assert sum(1 for r in rows if r.issues) == 3


def test_missing_fields_are_flagged_not_dropped(tmp_path):
    p = write(tmp_path, HEADER + "Co,500000,,100000,,5,,\n")
    [row] = read_listings(p)
    assert row.revenue is None and row.industry is None
    assert issues(row) == {
        ("revenue", "missing"),
        ("industry", "missing"),
        ("reason_for_sale", "missing"),
    }


def test_non_numeric_values_are_flagged(tmp_path):
    p = write(tmp_path, HEADER + "Co,lots,1.2X,1e,HVAC,ten,Retiring,abc\n")
    [row] = read_listings(p)
    assert row.asking_price is None and row.sde is None
    assert issues(row) == {
        ("asking_price", "not a number"),
        ("revenue", "not a number"),
        ("sde", "not a number"),
        ("years_in_business", "not a number"),
        ("seller_financing_pct", "not a number"),
    }
    # raw text is kept for the memo
    assert row.raw["asking_price"] == "lots"


def test_negative_sde_is_allowed(tmp_path):
    p = write(tmp_path, HEADER + "Co,500000,900000,-20000,HVAC,5,Retiring,\n")
    [row] = read_listings(p)
    assert row.sde == -20_000 and row.issues == []


def test_bad_price_and_revenue_are_flagged(tmp_path):
    p = write(tmp_path, HEADER + "Co,0,-5,100,HVAC,-1,Retiring,\n")
    [row] = read_listings(p)
    assert issues(row) == {
        ("asking_price", "must be above 0"),
        ("revenue", "cannot be negative"),
        ("years_in_business", "cannot be negative"),
    }


@pytest.mark.parametrize("raw", ["10%", "10", "0.10", " 10 % "])
def test_seller_pct_formats(tmp_path, raw):
    p = write(tmp_path, HEADER + f'Co,500000,900000,100000,HVAC,5,Retiring,"{raw}"\n')
    [row] = read_listings(p)
    assert row.seller_financing_pct == pytest.approx(0.10)


def test_seller_pct_over_100_is_flagged(tmp_path):
    p = write(tmp_path, HEADER + "Co,500000,900000,100000,HVAC,5,Retiring,150\n")
    [row] = read_listings(p)
    assert issues(row) == {("seller_financing_pct", "must be between 0% and 100%")}


def test_seller_pct_column_optional(tmp_path):
    header = HEADER.replace(",seller_financing_pct", "")
    p = write(tmp_path, header + "Co,500000,900000,100000,HVAC,5,Retiring\n")
    [row] = read_listings(p)
    assert row.seller_financing_pct is None and row.issues == []


def test_empty_file(tmp_path):
    with pytest.raises(EmptyCSVError):
        read_listings(write(tmp_path, ""))


def test_header_only(tmp_path):
    with pytest.raises(EmptyCSVError, match="no listings"):
        read_listings(write(tmp_path, HEADER))


def test_blank_lines_skipped(tmp_path):
    p = write(tmp_path, HEADER + "\n,,,,,,,\nCo,500000,900000,100000,HVAC,5,Retiring,\n")
    assert len(read_listings(p)) == 1


def test_missing_column(tmp_path):
    with pytest.raises(MissingColumnsError, match="sde"):
        read_listings(write(tmp_path, "name,asking_price,revenue\nCo,1,2\n"))


def test_header_case_and_bom(tmp_path):
    p = tmp_path / "in.csv"
    p.write_text("﻿" + HEADER.upper() + "Co,500000,900000,100000,HVAC,5,Retiring,\n")
    [row] = read_listings(p)
    assert row.name == "Co" and row.issues == []


@pytest.mark.parametrize("raw,value", [
    ("$1.1M", 1_100_000), ("1.2mm", 1_200_000), ("250k", 250_000),
    ("$250K", 250_000), ("1B", 1_000_000_000), ("$ 1.5 M", 1_500_000),
    ("1.2 million", 1_200_000), ("$1.2 Million", 1_200_000),
    ("250 thousand", 250_000), ("2 billion", 2_000_000_000),
])
def test_shorthand_amounts(tmp_path, raw, value):
    p = write(tmp_path, HEADER + f'Co,"{raw}",900000,100000,HVAC,5,Retiring,\n')
    [row] = read_listings(p)
    assert row.asking_price == pytest.approx(value)
    assert row.issues == []


@pytest.mark.parametrize("raw", ["k", "M", "1.2X", "million", "1.2 millions", "1.2 mil"])
def test_bad_shorthand_flagged(tmp_path, raw):
    p = write(tmp_path, HEADER + f'Co,"{raw}",900000,100000,HVAC,5,Retiring,\n')
    [row] = read_listings(p)
    assert ("asking_price", "not a number") in issues(row)
