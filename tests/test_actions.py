"""Actions: the one code path behind the connector and the web API."""

import contextlib

import pytest

from conftest import DEFAULT
from equanta.actions import Actions, ActionError, Saved
from equanta.report import DISCLAIMER
from equanta.store import ConflictError, MemoryStore

URL = "https://example.com/listing/123"
FIELDS = {
    "name": "Harbor Pest Control", "asking_price": "$1.1M", "revenue": "2.4 million", "sde": "380k",
    "industry": "pest control", "years_in_business": "14", "reason_for_sale": "Retiring",
    "seller_financing_pct": "10%",
}
QUOTES = {
    "asking_price": "Asking Price: $1,100,000",
    "revenue": "Gross Revenue: $2.4 million",
    "sde": "Cash Flow (SDE): $380K",
    "years_in_business": "Serving the area for 14 years",
    "seller_financing_pct": "Seller will finance 10%",
}
FINDING = {"topic": "market", "text": "Pest control demand is steady year round.",
           "sources": [{"title": "Industry report", "url": "https://example.com/report"}]}
RATING = {"score": 85, "reason": "Owner works about 5 hours a week; a manager runs routes.",
          "evidence": [URL]}


def make(store=None):
    return Actions(store or MemoryStore(), DEFAULT, today=lambda: "2026-11-27")


def test_add_returns_id_and_same_text():
    saved = make().add_listing(FIELDS, QUOTES, source_url=URL)
    assert isinstance(saved, Saved) and saved.listing_id == 1
    assert saved.text.startswith("Saved as portfolio ID 1:")
    assert DISCLAIMER in saved.text and "rank 1 of 1" in saved.text


def test_add_refuses_unquoted_number():
    store = MemoryStore()
    with pytest.raises(ActionError, match=r"^Not saved\."):
        make(store).add_listing(FIELDS, {})
    assert store.version == 0


def test_add_refuses_unknown_quote_field():
    store = MemoryStore()
    with pytest.raises(ActionError, match="quotes has unknown fields: color"):
        make(store).add_listing(FIELDS, {**QUOTES, "color": "blue"})
    assert store.version == 0


def test_add_strips_blank_fields_and_updates_on_readd():
    a = make()
    a.add_listing(FIELDS, QUOTES, source_url=URL)
    again = a.add_listing({**FIELDS, "name": "  "}, QUOTES, source_url=URL)
    assert again.listing_id == 1
    assert again.text.startswith("No changes since 2026-11-27 (#1 Harbor Pest Control)")


def test_status_note_research_ratings_gone_clear_remove_restore():
    a = make()
    a.add_listing(FIELDS, QUOTES, source_url=URL)

    text = a.set_status(1, "nda", "Call Monday")
    assert text.startswith("ID 1 Harbor Pest Control: ")
    assert 'Note: "Call Monday".' in text
    assert "A deep dive is available: ask Claude to research ID 1." in text

    assert a.save_research(1, "deep", [FINDING], researchers=4) == \
        "Saved 1 finding from 1 source for ID 1 (deep)."
    assert "Pest control demand is steady" in a.get_memo(1)

    text = a.save_ratings(1, {"hands_off": RATING})
    assert text.startswith("Saved 1 rating for ID 1. Full picture ")
    assert "1 of 4 rated" in text

    assert a.mark_gone(1) == "ID 1 Harbor Pest Control: marked no longer listed (since 2026-11-27)."
    assert a.mark_gone(1, False) == "ID 1 Harbor Pest Control: no longer marked as gone."

    text = a.clear_fields(1, ["revenue"])
    assert text.startswith("Cleared revenue (was 2.4 million) on #1 Harbor Pest Control")
    assert text.rstrip().endswith(DISCLAIMER)
    again = a.clear_fields(1, ["revenue"])
    assert again.startswith("Nothing to clear: ") and DISCLAIMER in again

    assert a.remove(1) == ("Removed ID 1: Harbor Pest Control. "
                           "It is archived; undo with restore_listing(listing_id=1).")
    assert a.show_portfolio() == "The portfolio is empty. Add a listing with add_listing."
    assert a.restore(1) == "Restored ID 1: Harbor Pest Control."
    assert [r.listing.row for r in a.results()] == [1]
    assert "Harbor Pest Control" in a.show_portfolio()


def test_show_portfolio_uses_the_store_label():
    a = make()
    a.add_listing(FIELDS, QUOTES, source_url=URL)
    assert MemoryStore.label in a.show_portfolio()


def test_unknown_id_and_bad_input_are_action_errors():
    a = make()
    a.add_listing(FIELDS, QUOTES, source_url=URL)
    with pytest.raises(ActionError, match="No listing with ID 9. Use show_portfolio"):
        a.get_memo(9)
    with pytest.raises(ActionError, match=r"^Not changed: .*#9"):
        a.set_status(9, "passed")
    with pytest.raises(ActionError, match=r"^Not saved: .*#9"):
        a.save_ratings(9, {"hands_off": RATING})
    with pytest.raises(ActionError, match=r"^Not changed: "):
        a.mark_gone(9)
    with pytest.raises(ActionError, match="#9"):
        a.remove(9)
    with pytest.raises(ActionError, match="#9"):
        a.restore(9)


class Racing(MemoryStore):
    """A store where someone else always saved in between."""

    @contextlib.contextmanager
    def change(self):
        with super().change() as data:
            yield data
            self.version += 1


def test_conflict_becomes_action_error():
    store = Racing()
    with pytest.raises(ActionError, match="changed while saving") as e:
        make(store).add_listing(FIELDS, QUOTES, source_url=URL)
    assert str(e.value).startswith("Not saved: ")
    assert store.doc["listings"] == []
    assert e.value.conflict is True


def test_other_refusals_are_not_conflicts():
    with pytest.raises(ActionError) as e:
        make().set_status(9, "passed")
    assert e.value.conflict is False


def test_unwritable_store_is_an_action_error():
    class Broken(MemoryStore):
        @contextlib.contextmanager
        def change(self):
            raise OSError(13, "Permission denied")
            yield  # pragma: no cover

        def read(self):
            raise OSError(13, "Permission denied")

    a = make(Broken())
    with pytest.raises(ActionError, match=r"^Not saved: can't write the portfolio \(Permission denied\)$"):
        a.add_listing(FIELDS, QUOTES)
    with pytest.raises(ActionError, match=r"^Not changed: can't write the portfolio \(Permission denied\)$"):
        a.mark_gone(1)
    with pytest.raises(ActionError, match=r"^can't write the portfolio \(Permission denied\)$"):
        a.remove(1)
    with pytest.raises(ActionError, match=r"^can't read the portfolio: Permission denied$"):
        a.show_portfolio()
