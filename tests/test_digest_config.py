"""The [digest] settings for the weekly email: loaded from both configs, bad values refused."""

import pytest

from conftest import DEFAULT, ROOT, SPEC
from equanta.config import ConfigError, load_config

CONFIG = ROOT / "config.toml"
NUMBERS = ("window_days", "max_lines", "text_max_chars", "max_per_run", "send_timeout_seconds", "idempotency_max_chars")


def test_digest_settings_load_from_both_configs():
    for cfg in (DEFAULT, SPEC):
        d = cfg.digest
        assert (d.window_days, d.max_lines, d.text_max_chars) == (7, 10, 80)
        assert d.from_address == "digest@equanta.co" and d.api_url == "https://api.resend.com/emails"
        assert d.max_per_run == 20 and d.send_timeout_seconds > 0 and d.idempotency_max_chars == 256


def test_every_digest_number_has_a_source_or_an_assumption_marker_in_both_files():
    for path in (CONFIG, ROOT / "tests" / "spec_config.toml"):
        block = path.read_text().split("[digest]")[1].split("\n[")[0]
        assert block.count("ASSUMPTION") >= len(NUMBERS)


def _with(tmp_path, key, value):
    out, inside = [], False  # other sections share some key names, so change only [digest]
    for line in CONFIG.read_text().splitlines():
        if line.startswith("["):
            inside = line.startswith("[digest]")
        out.append(f"{key} = {value}" if inside and line.startswith(f"{key} = ") else line)
    bad = tmp_path / "c.toml"
    bad.write_text("\n".join(out))
    return bad


@pytest.mark.parametrize("key", NUMBERS)
@pytest.mark.parametrize("value", ["0", "-1", "1.5", '"x"', "true"])
def test_bad_digest_numbers_are_refused(tmp_path, key, value):
    with pytest.raises(ConfigError, match=f"digest.{key}"):
        load_config(_with(tmp_path, key, value))


@pytest.mark.parametrize("value", ['""', '"no-at-sign"', '"a@b.test, c@d.test"', '"a@b.test\\nBcc: x@y.test"', "5"])
def test_a_bad_sender_is_refused(tmp_path, value):
    with pytest.raises(ConfigError, match="digest.from_address"):
        load_config(_with(tmp_path, "from_address", value))


@pytest.mark.parametrize("value", ['"http://api.resend.com/emails"', '"api.resend.com/emails"', '""',
                                   '"https://user:pw@api.resend.com/emails"', '"https://api.resend.com/emails?x=1"', "5"])
def test_a_bad_mail_address_is_refused(tmp_path, value):
    with pytest.raises(ConfigError, match="digest.api_url"):
        load_config(_with(tmp_path, "api_url", value))


def test_a_missing_digest_section_is_refused(tmp_path):
    text = CONFIG.read_text().replace("[digest]", "[digestx]")
    bad = tmp_path / "c.toml"
    bad.write_text(text)
    with pytest.raises(ConfigError, match="digest"):
        load_config(bad)
