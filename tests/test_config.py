import copy
import math
import re
import tomllib
from pathlib import Path

import pytest

from conftest import DEFAULT
from equanta.config import ConfigError, load_config, parse_config

ROOT = Path(__file__).resolve().parents[1]


def base_data():
    with (ROOT / "config.toml").open("rb") as f:
        return tomllib.load(f)


def test_default_config_loads():
    cfg = load_config(ROOT / "config.toml")
    a = cfg.assumptions
    assert (a.down_payment, a.term_years, a.dscr_threshold) == (0.20, 10, 1.25)
    assert cfg.loan_rate.mode == "prime_plus"
    assert math.isinf(cfg.loan_rate.tiers[-1].up_to)
    assert cfg.manager_salary.mode == "scaled"
    assert cfg.seller_note.include_in_dscr is True
    assert cfg.industries["hvac"].multiple_median == 2.8
    assert cfg.industries["pest control"].sde_margin_typical == pytest.approx(0.278)


def test_spec_config_loads():
    cfg = load_config(ROOT / "tests" / "spec_config.toml")
    assert cfg.loan_rate.mode == "fixed" and cfg.loan_rate.fixed_rate == 0.10
    assert cfg.manager_salary.mode == "fixed" and cfg.manager_salary.fixed == 80000


def test_industry_keys_are_lowercased():
    data = base_data()
    data["industries"] = {"HVAC ": {"fit": 70}}
    assert parse_config(data).industries["hvac"].fit == 70


def test_industry_needs_fit():
    data = base_data()
    data["industries"] = {"hvac": {"multiple_median": 2.8}}
    with pytest.raises(ConfigError, match="needs a fit"):
        parse_config(data)


def test_industry_unknown_setting():
    data = base_data()
    data["industries"] = {"hvac": {"fit": 70, "multipel_median": 2.8}}
    with pytest.raises(ConfigError, match="not a known setting"):
        parse_config(data)


def test_weights_must_sum_to_one():
    data = base_data()
    data["weights"]["multiple"] = 0.5
    with pytest.raises(ConfigError, match="add up to 1.0"):
        parse_config(data)


def test_missing_value_is_error():
    data = copy.deepcopy(base_data())
    del data["assumptions"]["term_years"]
    with pytest.raises(ConfigError, match="assumptions.term_years"):
        parse_config(data)


def test_non_numeric_value_is_error():
    data = base_data()
    data["assumptions"]["term_years"] = "ten"
    with pytest.raises(ConfigError, match="must be a number"):
        parse_config(data)


def test_bad_mode_is_error():
    data = base_data()
    data["manager_salary"]["mode"] = "sometimes"
    with pytest.raises(ConfigError, match="manager_salary.mode"):
        parse_config(data)


def test_include_in_dscr_must_be_bool():
    data = base_data()
    data["seller_note"]["include_in_dscr"] = "yes"
    with pytest.raises(ConfigError, match="true or false"):
        parse_config(data)


def test_last_tier_must_be_inf():
    data = base_data()
    data["loan_rate"]["tiers"][-1]["up_to"] = 1_000_000
    with pytest.raises(ConfigError, match="up_to = inf"):
        parse_config(data)


def test_tiers_must_be_ordered():
    data = base_data()
    t = data["loan_rate"]["tiers"]
    t[0], t[1] = t[1], t[0]
    with pytest.raises(ConfigError, match="in order"):
        parse_config(data)


def test_salary_min_above_max_is_error():
    data = base_data()
    data["manager_salary"]["min"] = 200000
    with pytest.raises(ConfigError, match="min <= max"):
        parse_config(data)


def test_missing_file_is_error(tmp_path):
    with pytest.raises(ConfigError, match="not found"):
        load_config(tmp_path / "nope.toml")


def _with_prime_checked(toml_value: str):
    # parse the value through real TOML, so dates come out as TOML dates
    data = base_data()
    data["loan_rate"]["prime_checked"] = tomllib.loads(f"v = {toml_value}")["v"]
    return parse_config(data)


@pytest.mark.parametrize("toml_value,shown", [
    ("2025-01-31", "2025-01-31"),      # TOML date
    ('"2025-01-31"', "2025-01-31"),    # quoted ISO string
    ('""', None),                      # blank means not set
])
def test_prime_checked_date_shown(toml_value, shown):
    # R5: the date prime was last checked shows in the assumptions line
    from equanta.report import assumptions_line
    cfg = _with_prime_checked(toml_value)
    assert cfg.loan_rate.prime_checked == shown
    assert (f"checked {shown}" in assumptions_line(cfg)) is (shown is not None)


@pytest.mark.parametrize("toml_value", ["2026", '"banana"', '"last week"', "2026-11-26T10:00:00"])
def test_prime_checked_rejects_non_dates(toml_value):
    with pytest.raises(ConfigError, match="prime_checked"):
        _with_prime_checked(toml_value)


def test_prime_checked_optional():
    from equanta.report import assumptions_line
    data = base_data()
    del data["loan_rate"]["prime_checked"]
    cfg = parse_config(data)
    assert cfg.loan_rate.prime_checked is None
    assert "checked" not in assumptions_line(cfg)



@pytest.mark.parametrize("key", ["confirm_seconds", "max_body_bytes"])
@pytest.mark.parametrize("bad", [0, -1, "3", True])
def test_app_settings_validated(key, bad):
    data = base_data()
    data["app"][key] = bad
    with pytest.raises(ConfigError, match="app"):
        parse_config(data)


def test_app_settings_loaded():
    cfg = load_config(ROOT / "config.toml")
    assert (cfg.app.confirm_seconds, cfg.app.max_body_bytes) == (3, 1024)


def test_online_section_required():
    data = base_data()
    del data["online"]
    with pytest.raises(ConfigError, match=r"missing \[online\] section"):
        parse_config(data)


def test_online_settings_loaded():
    from conftest import SPEC
    for cfg in (load_config(ROOT / "config.toml"), SPEC):
        o = cfg.online
        assert o.reader_model == "claude-haiku-5-5"
        assert (o.reader_max_tokens, o.page_text_max_chars) == (2000, 200000)
        assert (o.max_body_bytes, o.monthly_screens_max) == (1000000, 2000)
        assert o.import_max_bytes == 4000000
        assert o.db_timeout_seconds == 10
        assert (o.reader_timeout_seconds, o.reader_max_retries) == (30, 0)
        assert (o.auth_timeout_seconds, o.auth_max_response_bytes) == (10, 100000)
        assert (o.shortlist_size, o.lead_names_max) == ((3 if cfg is SPEC else 5), 3)  # SPEC is the frozen v0.1 copy


@pytest.mark.parametrize("key", ["reader_max_tokens", "reader_timeout_seconds", "page_text_max_chars", "max_body_bytes", "import_max_bytes", "monthly_screens_max", "db_timeout_seconds", "auth_timeout_seconds", "auth_max_response_bytes", "shortlist_size", "lead_names_max", "name_max_chars", "client_timeout_seconds", "login_wait_seconds"])
@pytest.mark.parametrize("bad", [0, -1, "3", True, 1.5])
def test_online_numbers_validated(key, bad):
    data = base_data()
    data["online"][key] = bad
    with pytest.raises(ConfigError, match="online"):
        parse_config(data)


@pytest.mark.parametrize("bad", [-1, "0", True, 1.5])
def test_reader_retries_must_be_a_whole_number_from_zero(bad):
    data = base_data()
    data["online"]["reader_max_retries"] = bad
    with pytest.raises(ConfigError, match="reader_max_retries"):
        parse_config(data)


@pytest.mark.parametrize("good", [0, 1, 2])
def test_reader_retries_accept_zero(good):
    data = base_data()
    data["online"]["reader_max_retries"] = good
    assert parse_config(data).online.reader_max_retries == good


@pytest.mark.parametrize("bad", ["", "  ", 5])
def test_online_reader_model_validated(bad):
    data = base_data()
    data["online"]["reader_model"] = bad
    with pytest.raises(ConfigError, match="online.reader_model"):
        parse_config(data)


# --- [site]: the hosted pages ---

SITE_NUMBERS = ["cookie_max_age_seconds", "google_verifier_seconds", "static_cache_seconds", "static_immutable_seconds",
                "preview_port", "form_max_bytes", "key_label_max_chars", "keys_max", "form_max_fields",
                "signin_max_failures", "signin_max_failures_per_email", "signin_lockout_seconds",
                "signin_max_tracked", "signin_email_max_chars", "preview_session_seconds",
                "early_access_max_per_window", "early_access_window_seconds", "early_access_email_max_chars",
                "early_access_page_rows", "secret_min_bytes", "live_retry_seconds", "early_access_max_per_window_total", "early_access_max_rows",
                "early_access_local_max_chars", "ipv6_prefix_bits",
                "unsubscribe_max_per_window", "unsubscribe_window_seconds",
                "signin_next_seconds", "next_path_max_chars", "retry_after_seconds", "security_txt_days"]


def test_site_section_required():
    data = base_data()
    del data["site"]
    with pytest.raises(ConfigError, match=r"missing \[site\] section"):
        parse_config(data)


def test_site_settings_loaded():
    from conftest import SPEC
    for cfg in (load_config(ROOT / "config.toml"), SPEC):
        s = cfg.site
        assert (s.cookie_max_age_seconds, s.google_verifier_seconds) == (2592000, 600)
        assert (s.static_cache_seconds, s.preview_port) == (300, 8765)
        assert s.static_immutable_seconds == 31536000
        assert (s.form_max_bytes, s.key_label_max_chars, s.keys_max) == (65536, 60, 20)
        assert (s.form_max_fields, s.signin_max_failures, s.signin_lockout_seconds) == (20, 5, 900)
        assert (s.signin_max_failures_per_email, s.signin_max_tracked, s.signin_email_max_chars) == (50, 10000, 320)
        assert (s.trusted_proxy_hops, s.preview_session_seconds) == (0, 3600)
        assert s.google_origin == "https://accounts.google.com"
        assert (s.early_access_max_per_window, s.early_access_window_seconds) == (5, 3600)
        assert (s.early_access_max_per_window_total, s.early_access_max_rows) == (200, 20000)
        assert (s.early_access_local_max_chars, s.ipv6_prefix_bits) == (64, 64)
        assert (s.early_access_email_max_chars, s.early_access_page_rows) == (254, 1000)
        # the shipped config has the owner's address; the frozen spec keeps its placeholder
        assert s.contact_email == ("hello@equanta.example" if cfg is SPEC else "support@equanta.co")
        assert (s.unsubscribe_max_per_window, s.unsubscribe_window_seconds) == (120, 3600)
        assert (s.signin_next_seconds, s.next_path_max_chars) == (600, 300)
        assert s.postal_address == ""  # blank until the owner supplies one: nothing can be sent


@pytest.mark.parametrize("bad", [5, None, True])
def test_site_postal_address_must_be_text(bad):
    data = base_data()
    data["site"]["postal_address"] = bad
    with pytest.raises(ConfigError, match="site.postal_address"):
        parse_config(data)


def test_site_postal_address_is_trimmed():
    data = base_data()
    data["site"]["postal_address"] = "  1 Main St, Town  "
    assert parse_config(data).site.postal_address == "1 Main St, Town"


@pytest.mark.parametrize("key", SITE_NUMBERS)
@pytest.mark.parametrize("bad", [0, -1, "3", True, 1.5])
def test_site_numbers_validated(key, bad):
    data = base_data()
    data["site"][key] = bad
    with pytest.raises(ConfigError, match=f"site.{key}"):
        parse_config(data)


@pytest.mark.parametrize("bad", [-1, "1", True, 1.5, None])
def test_site_trusted_proxy_hops_must_be_zero_or_more(bad):
    data = base_data()
    data["site"]["trusted_proxy_hops"] = bad
    with pytest.raises(ConfigError, match="site.trusted_proxy_hops"):
        parse_config(data)


def test_site_trusted_proxy_hops_zero_is_allowed():
    data = base_data()
    data["site"]["trusted_proxy_hops"] = 0
    assert parse_config(data).site.trusted_proxy_hops == 0


def test_site_email_limit_must_not_be_below_the_pair_limit():
    data = base_data()
    data["site"]["signin_max_failures_per_email"] = data["site"]["signin_max_failures"] - 1
    with pytest.raises(ConfigError, match="signin_max_failures_per_email"):
        parse_config(data)


def test_site_early_access_total_must_not_be_below_the_per_address_limit():
    data = base_data()
    data["site"]["early_access_max_per_window_total"] = data["site"]["early_access_max_per_window"] - 1
    with pytest.raises(ConfigError, match="early_access_max_per_window_total"):
        parse_config(data)


@pytest.mark.parametrize("bits", [129, 1000])
def test_site_ipv6_prefix_is_at_most_the_address_length(bits):
    data = base_data()
    data["site"]["ipv6_prefix_bits"] = bits
    with pytest.raises(ConfigError, match="ipv6_prefix_bits"):
        parse_config(data)


@pytest.mark.parametrize("days", [365, 1000])
def test_site_security_txt_expiry_must_be_under_a_year(days):
    data = base_data()
    data["site"]["security_txt_days"] = days
    with pytest.raises(ConfigError, match=r"site.security_txt_days must be 1 to 364"):
        parse_config(data)


def test_site_security_txt_expiry_edges_are_allowed():
    for days in (1, 364):
        data = base_data()
        data["site"]["security_txt_days"] = days
        assert parse_config(data).site.security_txt_days == days


@pytest.mark.parametrize("secs", [31536001, 10**9])
def test_site_static_immutable_has_a_ceiling_of_one_year(secs):
    data = base_data()
    data["site"]["static_immutable_seconds"] = secs
    with pytest.raises(ConfigError, match=r"site.static_immutable_seconds must be 1 to 31536000"):
        parse_config(data)


def test_site_static_immutable_is_not_shorter_than_the_short_cache():
    data = base_data()
    data["site"]["static_immutable_seconds"] = data["site"]["static_cache_seconds"] - 1
    with pytest.raises(ConfigError, match="not be shorter"):
        parse_config(data)


@pytest.mark.parametrize("secs", [86401, 10**7])
def test_site_retry_after_has_a_ceiling_of_one_day(secs):
    data = base_data()
    data["site"]["retry_after_seconds"] = secs
    with pytest.raises(ConfigError, match=r"site.retry_after_seconds must be 1 to 86400"):
        parse_config(data)


def test_site_retry_after_edges_are_allowed():
    for secs in (1, 86400):
        data = base_data()
        data["site"]["retry_after_seconds"] = secs
        assert parse_config(data).site.retry_after_seconds == secs


def test_site_port_is_a_port():
    data = base_data()
    data["site"]["preview_port"] = 70000
    with pytest.raises(ConfigError, match="site.preview_port"):
        parse_config(data)


@pytest.mark.parametrize("bad", ["", "nobody", "a@b", "a b@c.test", "a@b.test<x>", 'a"@b.test', "a@@b.test", 5, None])
def test_site_contact_email_validated(bad):
    data = base_data()
    data["site"]["contact_email"] = bad
    with pytest.raises(ConfigError, match="site.contact_email"):
        parse_config(data)


def test_site_analytics_is_on_in_the_shipped_config_and_off_in_the_frozen_spec():
    from conftest import SPEC
    shipped = load_config(ROOT / "config.toml")
    assert shipped.site.analytics_enabled is True and shipped.site.analytics_script_path == "/_vercel/insights/script.js"
    assert SPEC.site.analytics_enabled is False and SPEC.site.analytics_script_path == ""


@pytest.mark.parametrize("path", ["/_vercel/insights/script.js", "/a1b2c3/script.js", "/va.js"])
def test_site_analytics_accepts_a_same_origin_path(path):
    data = base_data()
    data["site"]["analytics_enabled"], data["site"]["analytics_script_path"] = True, path
    assert parse_config(data).site.analytics_script_path == path


@pytest.mark.parametrize("path", ["", "script.js", "//cdn.test/script.js", "https://cdn.test/script.js",
                                  "/a//script.js", "/a b/script.js", '/a"b.js', "/a'b.js", "/a\\b.js", "/a/../b.js",
                                  "/a?x=1", "/a#x", "/a<b>.js", "/", 5, None])
def test_site_analytics_enabled_needs_a_strict_path(path):
    data = base_data()
    data["site"]["analytics_enabled"], data["site"]["analytics_script_path"] = True, path
    with pytest.raises(ConfigError, match="site.analytics_script_path"):
        parse_config(data)


def test_site_analytics_disabled_still_checks_a_set_path():
    data = base_data()
    data["site"]["analytics_script_path"] = "//cdn.test/x.js"  # off, but a bad value is not left lying around
    with pytest.raises(ConfigError, match="site.analytics_script_path"):
        parse_config(data)


@pytest.mark.parametrize("bad", ["yes", 1, None])
def test_site_analytics_enabled_must_be_true_or_false(bad):
    data = base_data()
    data["site"]["analytics_enabled"] = bad
    with pytest.raises(ConfigError, match="site.analytics_enabled"):
        parse_config(data)


@pytest.mark.parametrize("bad", ["", "accounts.google.com", "http://accounts.google.com", "https://a.com/path",
                                 "https://a.com?x=1", "https://u@a.com", 5])
def test_site_google_origin_validated(bad):
    data = base_data()
    data["site"]["google_origin"] = bad
    with pytest.raises(ConfigError, match="site.google_origin"):
        parse_config(data)


@pytest.mark.parametrize("value,ok", [("https://a.com", True), ("https://a.com:8443", True), ("https://a.com/", False),
                                      ("http://a.com", False), ("https://u@a.com", False), ("https://a.com#x", False),
                                      ("https://a.com:x", False), ("https://[::1]:8443", True), (None, False)])
def test_is_https_origin(value, ok):
    from equanta.config import is_https_origin
    assert is_https_origin(value) is ok


def _industry(**kw):
    data = base_data()
    data["industries"] = {"hvac": {"fit": 70, **kw}}
    return data


def test_multiple_needs_its_basis():
    with pytest.raises(ConfigError, match="multiple_basis is needed"):
        parse_config(_industry(multiple_median=2.8))
    with pytest.raises(ConfigError, match="needs a multiple_median"):
        parse_config(_industry(multiple_basis="median"))
    with pytest.raises(ConfigError, match='"median" or "average"'):
        parse_config(_industry(multiple_median=2.8, multiple_basis="mean"))
    with pytest.raises(ConfigError, match='"median" or "average"'):
        parse_config(_industry(multiple_median=2.8, multiple_basis=3))
    ind = parse_config(_industry(multiple_median=2.8, multiple_basis="average")).industries["hvac"]
    assert (ind.multiple_median, ind.multiple_basis) == (2.8, "average")


def test_shipped_multiples_say_median_or_average():
    cfg = load_config(Path(__file__).resolve().parents[1] / "config.toml")
    withs = {k: i for k, i in cfg.industries.items() if i.multiple_median is not None}
    assert withs and all(i.multiple_basis in ("median", "average") for i in withs.values())
    # the figures found only as averages are labelled so; the BizBuySell ones are medians
    averages = {k for k, i in withs.items() if i.multiple_basis == "average"}
    # retail's 2.26 came from an unverified search excerpt that matches calk-usa's average, so it says average
    assert averages == {"hvac", "pest control", "laundromat", "manufacturing", "services", "restaurant", "retail"}
    assert cfg.industries["retail"].multiple_median == 2.26
    assert cfg.industries["restaurant"].multiple_median == 2.26  # BizBuySell average, replacing calk-usa's 1.85


def test_shipped_benchmark_comments_are_honest():
    text = (Path(__file__).resolve().parents[1] / "config.toml").read_text(encoding="utf-8")
    assert "overstates the typical deal" not in text  # not backed by a source (the car wash median is above its average)
    for line in text.splitlines():
        if line.startswith("multiple_median") and "search excerpt" in line:
            assert "ASSUMPTION (" in line, line


def test_shipped_config_names_no_internal_board_ids():
    # config.toml is a public file: sources stay, internal board numbers go
    text = (Path(__file__).resolve().parents[1] / "config.toml").read_text(encoding="utf-8")
    assert not re.findall(r"\bB\d{2}\b", text)


# --- SBA loan cap, seller-note equity share and add-back categories ---

def test_sba_max_loan_and_limited_share():
    cfg = load_config(ROOT / "config.toml")
    assert cfg.sba.max_loan == 5_000_000
    assert cfg.sba.max_limited_equity_share == 0.5


def test_addback_categories_loaded():
    cats = load_config(ROOT / "config.toml").addbacks.categories
    assert list(cats) == ["owner_salary", "owner_benefits", "personal_expenses", "depreciation_amortization",
                          "interest", "one_time", "family_payroll", "pro_forma", "unreported_cash", "other"]
    accepted = {"owner_salary", "depreciation_amortization", "interest"}
    rejected = {"pro_forma", "unreported_cash"}
    for key, c in cats.items():
        want = "accepted" if key in accepted else "rejected" if key in rejected else "needs_proof"
        assert (c.key, c.treatment) == (key, want)
        assert c.label.strip()
        assert c.proof.strip() or c.treatment == "accepted"
        assert c.source.startswith(("http", "ASSUMPTION")), key


def test_addback_bad_treatment_refused():
    data = base_data()
    data["addbacks"]["categories"]["one_time"]["treatment"] = "maybe"
    with pytest.raises(ConfigError, match="addbacks.categories.one_time.treatment"):
        parse_config(data)


def test_addback_limits():
    a = load_config(ROOT / "config.toml").addbacks
    assert (a.max_rows, a.max_label_chars, a.form_blank_rows) == (30, 80, 5)


@pytest.mark.parametrize("key,bad", [("max_loan", 0), ("max_loan", "5000000"), ("max_limited_equity_share", 0),
                                     ("max_limited_equity_share", 1.5)])
def test_bad_new_sba_values_refused(key, bad):
    data = base_data()
    data["sba"][key] = bad
    with pytest.raises(ConfigError, match=f"sba.{key}"):
        parse_config(data)


@pytest.mark.parametrize("key", ["max_loan", "max_limited_equity_share"])
def test_missing_new_sba_key_refused(key):
    data = base_data()
    del data["sba"][key]
    with pytest.raises(ConfigError, match=f"sba.{key}"):
        parse_config(data)


@pytest.mark.parametrize("key,bad", [("max_rows", 0), ("max_rows", 2.5), ("max_label_chars", -1), ("form_blank_rows", 0)])
def test_bad_addback_limits_refused(key, bad):
    data = base_data()
    data["addbacks"][key] = bad
    with pytest.raises(ConfigError, match=f"addbacks.{key}"):
        parse_config(data)


@pytest.mark.parametrize("field,bad", [("label", ""), ("source", "somewhere"), ("source", "")])
def test_bad_addback_category_text_refused(field, bad):
    data = base_data()
    data["addbacks"]["categories"]["pro_forma"][field] = bad
    with pytest.raises(ConfigError, match=f"addbacks.categories.pro_forma.{field}"):
        parse_config(data)


def test_non_accepted_category_needs_proof_text():
    data = base_data()
    data["addbacks"]["categories"]["one_time"]["proof"] = ""
    with pytest.raises(ConfigError, match="addbacks.categories.one_time.proof"):
        parse_config(data)


def test_addbacks_section_required():
    data = base_data()
    del data["addbacks"]
    with pytest.raises(ConfigError, match="addbacks"):
        parse_config(data)


# --- review fix: price step and cash limit live in config ---

def test_afford_limits_are_in_config():
    assert (DEFAULT.afford.price_step, DEFAULT.afford.max_cash) == (1_000, 1_000_000_000)


@pytest.mark.parametrize("key,bad", [("price_step", 0), ("price_step", -1), ("price_step", True), ("max_cash", 0),
                                     ("max_cash", "1e9"), ("max_cash", -5)])
def test_bad_afford_limits_refused(key, bad):
    data = base_data()
    data["afford"][key] = bad
    with pytest.raises(ConfigError, match=f"afford.{key}"):
        parse_config(data)


def test_missing_afford_section_refused():
    data = base_data()
    del data["afford"]
    with pytest.raises(ConfigError, match="afford"):
        parse_config(data)


# --- review fix: the SBA shares must stay below 1 ---

@pytest.mark.parametrize("key", ["min_equity_injection", "max_limited_equity_share"])
@pytest.mark.parametrize("bad", [1, 1.0, 1.5, 0, -0.1])
def test_sba_shares_must_be_between_0_and_1(key, bad):
    data = base_data()
    data["sba"][key] = bad
    with pytest.raises(ConfigError, match=f"sba.{key}"):
        parse_config(data)
