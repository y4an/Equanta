"""The [queue] settings for "Send to Equanta": loaded from both configs, bad values refused."""

import pytest

from conftest import DEFAULT, ROOT, SPEC
from equanta.config import ConfigError, load_config

CONFIG = ROOT / "config.toml"
KEYS = ("items_max", "text_max_chars", "title_max_chars", "url_max_chars", "body_max_bytes")


def test_queue_settings_load_from_both_configs():
    for cfg in (DEFAULT, SPEC):
        assert cfg.queue.items_max == 25
        assert cfg.queue.text_max_chars == 12000
        assert cfg.queue.title_max_chars == 200
        assert cfg.queue.url_max_chars == 2000
        assert cfg.queue.body_max_bytes == 100000


def test_every_queue_number_is_marked_assumption_in_both_files():
    for path in (CONFIG, ROOT / "tests" / "spec_config.toml"):
        block = path.read_text().split("[queue]")[1].split("\n[")[0]
        assert block.count("ASSUMPTION") >= len(KEYS)


def _with(tmp_path, key, value):
    out, in_queue = [], False  # other sections share some key names, so change only [queue]
    for line in CONFIG.read_text().splitlines():
        if line.startswith("["):
            in_queue = line.startswith("[queue]")
        out.append(f"{key} = {value}" if in_queue and line.startswith(f"{key} = ") else line)
    bad = tmp_path / "c.toml"
    bad.write_text("\n".join(out))
    return bad


@pytest.mark.parametrize("key", KEYS)
@pytest.mark.parametrize("value", ["0", "-1", "1.5", '"x"', "true"])
def test_bad_queue_values_are_refused_with_a_clear_message(tmp_path, key, value):
    with pytest.raises(ConfigError, match=rf"queue\.{key} must be a whole number above 0"):
        load_config(_with(tmp_path, key, value))


def test_a_missing_queue_table_is_refused(tmp_path):
    bad = tmp_path / "c.toml"
    bad.write_text(CONFIG.read_text().replace("[queue]", "[queue_gone]"))
    with pytest.raises(ConfigError, match=r"\[queue\]"):
        load_config(bad)
