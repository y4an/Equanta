"""notes_from_toml: reads config.toml's own comments into tags and notes."""

from pathlib import Path

from equanta.web.views.assumptions import ASSUMPTION, CHOICE, SOURCED, SPEC, notes_from_toml

ROOT = Path(__file__).resolve().parents[1]
REAL = notes_from_toml((ROOT / "config.toml").read_text(encoding="utf-8"))


def test_real_config_prime_is_sourced():
    tag, text = REAL["loan_rate.prime_rate"]
    assert tag == SOURCED == "Sourced"
    assert "WSJ prime" in text and "2026-09-17" in text


def test_real_config_salary_notes():
    tag, text = REAL["manager_salary.pct_of_revenue"]
    assert tag == CHOICE == "Your choice"
    assert "Chosen 2026-11-26" in text and "replacement manager" in text.lower()
    tag, text = REAL["manager_salary.max"]
    assert tag == SOURCED and "BLS" in text
    assert REAL["manager_salary.min"][0] == CHOICE


def test_real_config_assumption_keys():
    for key in ("weights.multiple", "factors.unrated_score", "glance.good_at", "stress.good_at",
                "verdict.move_at", "scoring.cash_return_worst", "changes.recent_days", "online.shortlist_size"):
        assert REAL[key][0] == ASSUMPTION == "Assumption", key
    # the marker word is the tag, so it is not repeated in the text
    assert "ASSUMPTION" not in REAL["factors.unrated_score"][1]
    assert "cautious" in REAL["factors.unrated_score"][1]


def test_continuation_lines_are_joined():
    tag, text = REAL["assumptions.down_payment"]
    assert tag == CHOICE and "SBA 7(a) minimum equity injection is 10%" in text and "more conservative choice" in text
    assert "\n" not in text and "  " not in text


def test_section_note_and_inheritance():
    assert REAL["weights"][0] == ASSUMPTION
    # a key with no comment of its own takes its section's tag
    assert REAL["weights.industry"] == (ASSUMPTION, "")
    assert REAL["weights.risk"][0] == ASSUMPTION


def test_block_above_a_table_header_is_its_note():
    tag, text = REAL["loan_rate.tiers"]
    assert tag == SOURCED and "SBA 7(a) variable-rate" in text and "worst case" in text


def test_file_preface_is_not_a_note():
    assert "assumptions" not in REAL  # the opening comment block describes the file, not a section
    assert not any("Last researched" in t for _, t in REAL.values())


def test_industry_block_names_its_sources():
    assert REAL["industries.hvac"][0] == SOURCED  # a block of sources, not a "your view"


def test_quoted_section_names_and_industries():
    assert REAL["industries.pest control.multiple_median"] == (SOURCED, "hyperresearch 2025")
    assert REAL["industries.hvac.fit"] == (CHOICE, "")


def test_spec_marker_gives_the_from_the_spec_tag():
    for key in ("scoring.multiple_best", "scoring.multiple_worst", "scoring.dscr_best", "scoring.dscr_worst",
                "scoring.risk_flag_penalty", "scoring.min_years", "scoring.sde_revenue_max",
                "seller_note.include_in_dscr", "manager_salary.fixed"):
        assert REAL[key][0] == SPEC == "From the spec", key
    tag, text = REAL["seller_note.include_in_dscr"]
    assert "DSCR counts the note" in text
    # the tag says where it came from, so the marker words are not repeated in the note
    assert "FROM THE SPEC" not in text and "original v0.1" not in text


def test_spec_marker_in_small_input():
    n = notes_from_toml("[a]\nx = 1  # FROM THE SPEC: the original v0.1 screening spec. Fewer is a flag\n"
                        "y = 2  # FROM THE SPEC: the original v0.1 screening spec\n")
    assert n["a.x"] == (SPEC, "Fewer is a flag")
    assert n["a.y"] == (SPEC, "")


def test_assumption_wins_over_the_spec_marker():
    n = notes_from_toml("[a]\nx = 1  # FROM THE SPEC: the original v0.1 screening spec. ASSUMPTION: also guessed\n")
    assert n["a.x"][0] == ASSUMPTION


def test_small_inputs():
    toml = (
        "# preface\n\n"
        "[a]  # section note. ASSUMPTION: guess\n"
        "x = 1  # first part\n"
        "       # second part\n"
        "y = 2\n"
        "z = \"has # inside\"  # real comment\n"
        "\n"
        "# block over b\n"
        "[b]\n"
        "w = 3  # OWNER'S CHOICE (2026-01-02). kept\n"
    )
    n = notes_from_toml(toml)
    assert n["a"] == (ASSUMPTION, "section note. guess")
    assert n["a.x"] == (ASSUMPTION, "first part second part")
    assert n["a.y"] == (ASSUMPTION, "")
    assert n["a.z"] == (ASSUMPTION, "real comment")
    assert n["b"] == ("", "block over b")
    assert n["b.w"] == (CHOICE, "Chosen 2026-01-02. Kept")


def test_empty_text():
    assert notes_from_toml("") == {}
