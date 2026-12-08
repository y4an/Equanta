from pathlib import Path

from equanta.cli import main
from conftest import SPEC
from equanta.memo import memo_filename, render_memo, slug
from equanta.models import Issue, Listing
from equanta.report import DISCLAIMER
from equanta.scoring import score_listing

ROOT = Path(__file__).resolve().parents[1]
CFG = SPEC
FIXTURE = ROOT / "fixtures" / "sample_listings.csv"


def listing(**kw):
    base = dict(
        row=2, name="Test Co", asking_price=600_000, revenue=1_500_000, sde=200_000,
        industry="HVAC", years_in_business=10, reason_for_sale="retiring",
    )
    base.update(kw)
    return Listing(**base)


def test_memo_has_all_sections_and_disclaimer():
    text = render_memo(1, 1, score_listing(listing(), CFG), CFG)
    for heading in ("## Inputs", "## Metrics", "## Score breakdown", "## Red flags to verify"):
        assert heading in text
    assert DISCLAIMER in text
    assert "| Multiple | 3.00x |" in text
    assert "| DSCR | 1.58 |" in text
    assert "$480,000" in text  # loan
    assert "**Total** | | | | **" in text


def test_memo_shows_bad_inputs_and_na_reasons():
    l = listing(sde=None, reason_for_sale=None)
    l.raw = {"sde": "n/a"}
    l.issues = [Issue("sde", "n/a", "not a number"), Issue("reason_for_sale", "", "missing")]
    text = render_memo(3, 5, score_listing(l, CFG), CFG)
    assert '| sde | "n/a" | ⚠ not a number |' in text
    assert "| reason_for_sale | (blank) | ⚠ missing |" in text
    assert "n/a: missing sde" in text
    assert "- Data: SDE not a number" in text


def test_capped_memo_shows_both_totals():
    r = score_listing(listing(revenue=400_000, sde=230_000, asking_price=180_000), CFG)
    text = render_memo(1, 1, r, CFG)
    assert "Sum of parts" in text and "Total (capped)" in text
    assert "capped at 50" in text


def test_clean_memo_says_no_flags_found():
    text = render_memo(1, 1, score_listing(listing(), CFG), CFG)
    assert "None found by screening" in text


def test_filenames():
    assert slug("Sample Co A - HVAC / Service!") == "sample-co-a-hvac-service"
    assert slug("***") == "listing"
    r = score_listing(listing(name=None), CFG)
    assert memo_filename(7, r) == "07-unnamed-row-2.md"


def test_cli_writes_one_memo_per_listing(tmp_path):
    out = tmp_path / "out"
    main([str(FIXTURE), "--config", str(ROOT / "config.toml"), "--out", str(out)])
    memos = sorted(p for p in out.glob("*.md") if p.name != "ranked.md")
    assert len(memos) == 10
    assert memos[0].name.startswith("01-")
    for m in memos:
        assert DISCLAIMER in m.read_text()
    # table links to memos
    assert f"]({memos[0].name})" in (out / "ranked.md").read_text()


def test_cli_clears_stale_memos_only(tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    (out / "99-old-listing.md").write_text("old memo\n\n" + DISCLAIMER + "\n")
    (out / "notes.md").write_text("mine")
    (out / "01-my-notes.md").write_text("mine too")  # memo-like name, not ours (P9)
    main([str(FIXTURE), "--config", str(ROOT / "config.toml"), "--out", str(out)])
    assert not (out / "99-old-listing.md").exists()
    assert (out / "notes.md").read_text() == "mine"
    assert (out / "01-my-notes.md").read_text() == "mine too"


def test_memos_carry_marker_and_old_marked_memos_are_cleared(tmp_path):
    from equanta.memo import MEMO_MARKER
    out = tmp_path / "out"
    out.mkdir()
    (out / "98-old.md").write_text(MEMO_MARKER + "\n# old memo, older disclaimer wording\n")
    main([str(FIXTURE), "--config", str(ROOT / "config.toml"), "--out", str(out)])
    assert not (out / "98-old.md").exists()
    first = sorted(out.glob("01-*.md"))[0].read_text().splitlines()[0]
    assert first == MEMO_MARKER


# --- Can you afford it? ---

def test_memo_has_the_afford_panel_and_never_the_cash():
    from equanta.afford import AddBack
    l = listing(origin="portfolio #1", addbacks=[AddBack("Owner pay", 50_000, "owner_salary"),
                                                  AddBack("Projected savings", 30_000, "pro_forma")])
    text = render_memo(1, 1, score_listing(l, CFG), CFG)
    assert "## Can you afford it?" in text
    assert "**Highest price the earnings support: $" in text
    assert "This assumes the SBA minimum: 10% down, a 10-year loan, no seller payments during the loan." in text
    assert 'Add your cash on the website or with "equanta profile --cash" to see what your cash covers.' in text
    assert "Your cash covers" not in text and "Add the cash you can put in" not in text
    assert "| Add-back | Amount | Lenders usually | Proof |" in text
    assert "| Projected savings | $30,000 | reject |" in text
    assert "Earnings a lender would count: $170,000 (of $200,000). Without proof: $170,000." in text
    assert "Screening only, not financial advice." in text


def test_memo_panel_with_no_add_backs_has_no_table():
    text = render_memo(1, 1, score_listing(listing(), CFG), CFG)
    assert "## Can you afford it?" in text and "| Add-back |" not in text


def test_memo_table_escapes_a_hostile_label():
    from equanta.afford import AddBack
    hostile = '"><script>x</script>|=1+1'
    text = render_memo(1, 1, score_listing(listing(origin="portfolio #1", addbacks=[AddBack(hostile, 100, "other")]), CFG), CFG)
    assert "<script>x</script>" not in text and "\\|=1+1" in text
    row = next(l for l in text.splitlines() if "=1+1" in l)
    assert row.count("|") - row.count("\\|") == 5  # four cells, nothing split by the label's own bar
