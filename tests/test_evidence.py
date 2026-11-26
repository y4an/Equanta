import pytest

from screenr.evidence import check_quotes


@pytest.mark.parametrize("field,value,quote", [
    ("asking_price", "$1.1M", "Asking Price: $1,100,000"),
    ("asking_price", "1100000", "Price: $1.1 million (firm)"),
    ("revenue", "2.4 million", "Gross Revenue $2,400,000 (2025)"),
    ("sde", "380k", "Cash flow (SDE): $380K"),
    ("years_in_business", "14", "In business for 14 years"),
    ("seller_financing_pct", "10%", "Seller will carry 10% of the price"),
    ("seller_financing_pct", "0.10", "Owner financing: 10%"),
])
def test_value_found_in_quote(field, value, quote):
    assert check_quotes({field: value}, {field: quote}) == []


@pytest.mark.parametrize("field,value,quote", [
    ("asking_price", "$1.2M", "Asking Price: $1,100,000"),          # misread
    ("revenue", "600000", "Monthly revenue $50,000"),                # converted
    ("years_in_business", "14", "Established 2012"),                 # computed
    ("sde", "380k", "Cash flow available on request"),               # not there
    ("seller_financing_pct", "10%", "Seller financing available"),   # guessed
])
def test_value_not_in_quote_is_refused(field, value, quote):
    problems = check_quotes({field: value}, {field: quote})
    assert len(problems) == 1 and field in problems[0]


def test_number_without_quote_is_refused():
    problems = check_quotes({"sde": "380k"}, {})
    assert problems and "quote" in problems[0]


def test_text_fields_and_blanks_need_no_quote():
    fields = {"name": "Harbor Pest", "industry": "pest control", "reason_for_sale": "Retiring", "sde": ""}
    assert check_quotes(fields, {}) == []


def test_unparseable_value_is_left_for_ingest_to_flag():
    # ingest flags "call for price" as not a number; no quote check needed
    assert check_quotes({"asking_price": "call for price"}, {}) == []
