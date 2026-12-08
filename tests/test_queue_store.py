"""The "Send to Equanta" queue in the portfolio file: adding, replacing, caps, cleaning, removing."""

import json
from dataclasses import replace

import pytest

from conftest import DEFAULT
from equanta.actions import ActionError, Actions
from equanta.portfolio import (
    PortfolioError, add, empty, load, queue_add, queue_item, queue_remove, queue_summaries, validate,
)
from equanta.store import FileStore, MemoryStore

Q = DEFAULT.queue
URL = "https://example.com/listing/123"
TODAY = "2026-12-08"
FIELDS = dict(name="Harbor Pest Control", asking_price="$1.1M", revenue="2.4 million", sde="380k",
              industry="pest control", years_in_business="14", reason_for_sale="Retiring",
              seller_financing_pct="10%")


def put(data, url=URL, title="A page", text="Some page text", today=TODAY, cfg=Q):
    return queue_add(data, url, title, text, today, cfg)


def items(data):
    return data.get("queue", {}).get("items", [])


# --- adding ---

def test_add_saves_the_page_in_a_top_level_queue_key():
    data = empty()
    r = put(data, title="Harbor Pest Control for sale", text="Asking $1.1M")
    assert data["queue"] == {"next_id": 2, "items": [
        {"id": 1, "url": URL, "title": "Harbor Pest Control for sale", "text": "Asking $1.1M", "saved_at": TODAY}]}
    assert (r.entry["id"], r.replaced, r.truncated, r.saved_as) == (1, False, False, None)
    assert "profile" not in data and all("queue" not in e for e in data["listings"])
    validate(data)


def test_empty_portfolio_has_no_queue_key_until_the_first_save():
    assert "queue" not in empty()


def test_order_is_oldest_first_and_ids_count_up():
    data = empty()
    for n in range(3):
        put(data, url=f"https://example.com/p/{n}", today=f"2026-12-0{n + 1}")
    assert [i["id"] for i in items(data)] == [1, 2, 3]
    assert [i["saved_at"] for i in items(data)] == ["2026-12-01", "2026-12-02", "2026-12-03"]


def test_tracking_parameters_are_dropped_from_the_saved_link():
    data = empty()
    put(data, url=URL + "?utm_source=mail&id=7&fbclid=x")
    assert items(data)[0]["url"] == URL + "?id=7"


def test_same_link_replaces_in_place_and_keeps_id_and_place():
    data = empty()
    put(data, url="https://example.com/a", title="first", text="old a", today="2026-12-01")
    put(data, url="https://example.com/b", title="second", text="b", today="2026-12-02")
    r = put(data, url="https://example.com/a?utm_campaign=x&utm_medium=y", title="first again", text="new a",
            today="2026-12-05")
    assert r.replaced and r.entry["id"] == 1
    assert [(i["id"], i["url"], i["title"], i["text"], i["saved_at"]) for i in items(data)] == [
        (1, "https://example.com/a", "first again", "new a", "2026-12-05"),
        (2, "https://example.com/b", "second", "b", "2026-12-02"),
    ]
    assert data["queue"]["next_id"] == 3  # a replace takes no new id


def test_cap_refuses_a_new_page_but_allows_a_replace_when_full():
    cap = replace(Q, items_max=3)
    data = empty()
    for n in range(3):
        put(data, url=f"https://example.com/p/{n}", cfg=cap)
    before = json.dumps(data)
    with pytest.raises(PortfolioError, match=r"The queue is full \(3 pages waiting\)\. In Claude on your Mac, "
                                             r'ask: "Screen my Equanta queue\." Or remove some on your dashboard\.'):
        put(data, url="https://example.com/new", cfg=cap)
    assert json.dumps(data) == before
    r = put(data, url="https://example.com/p/1", text="fresh", cfg=cap)  # same link, already waiting
    assert r.replaced and len(items(data)) == 3 and items(data)[1]["text"] == "fresh"


def test_default_cap_is_25():
    data = empty()
    for n in range(Q.items_max):
        put(data, url=f"https://example.com/p/{n}")
    with pytest.raises(PortfolioError, match=r"full \(25 pages waiting\)"):
        put(data, url="https://example.com/one-more")


def test_a_link_that_is_a_saved_listing_is_still_queued_and_says_which():
    data = empty()
    entry = add(data, FIELDS, source_url=URL, today=TODAY)
    r = put(data, url=URL + "?utm_source=x")
    assert r.saved_as == entry["id"] == 1
    assert len(items(data)) == 1


# --- cleaning ---

def test_long_text_is_cut_at_the_cap_and_says_so():
    cap = replace(Q, text_max_chars=50)
    data = empty()
    r = put(data, text="word " * 100, cfg=cap)
    assert r.truncated and len(items(data)[0]["text"]) <= 50
    assert not put(empty(), text="x" * 50, cfg=cap).truncated  # exactly at the cap is not cut


def test_nul_and_control_characters_are_removed_but_newline_and_tab_stay():
    data = empty()
    put(data, text="a\x00b\x01c\x07d\x1fe\x7ff\x85g\ttab\nline\r\nnext\rlast")
    assert items(data)[0]["text"] == "abcdefg\ttab\nline\nnext\nlast"


def test_lone_surrogates_are_removed_so_the_file_can_be_written():
    data = empty()
    put(data, title="t\ud800itle", text="te\udc00xt \ud83d")
    item = items(data)[0]
    assert item["title"] == "title" and item["text"] == "text"
    json.dumps(data, ensure_ascii=False).encode("utf-8")  # does not raise


def test_runs_of_spaces_and_blank_lines_collapse():
    data = empty()
    put(data, text="  one     two  \n\n\n\n\nthree\n\nfour   ")
    assert items(data)[0]["text"] == "one two \n\nthree\n\nfour"


def test_title_is_one_line_and_cut():
    cap = replace(Q, title_max_chars=10)
    data = empty()
    put(data, title="  Line one\nline\ttwo and more  ", cfg=cap)
    assert items(data)[0]["title"] == "Line one l"
    put(data, url="https://example.com/b", title="")  # a blank title is allowed
    assert items(data)[1]["title"] == ""


@pytest.mark.parametrize("text", ["", "   \n\t ", "\x00\x01", "\ud800"])
def test_blank_text_is_refused(text):
    data = empty()
    with pytest.raises(PortfolioError, match="no page text"):
        put(data, text=text)
    assert "queue" not in data


@pytest.mark.parametrize("url", [
    "https://example.com/\ud800", "https://exa\udc00mple.com/",  # a lone surrogate is a bad link
    "javascript:alert(1)", "file:///etc/passwd", "ftp://example.com/x", "https://exa mple.com/x",
    "https://example.com/<b>", "", "   ", "example.com/page", "https://example.com/\x00",
])
def test_bad_links_are_refused_and_nothing_is_saved(url):
    data = empty()
    with pytest.raises(PortfolioError):
        put(data, url=url)
    assert "queue" not in data


def test_a_link_over_the_cap_is_refused():
    data = empty()
    with pytest.raises(PortfolioError, match="too long"):
        put(data, url="https://example.com/" + "a" * Q.url_max_chars)
    assert put(data, url=("https://example.com/" + "a" * Q.url_max_chars)[: Q.url_max_chars]).entry["id"] == 1


@pytest.mark.parametrize("kw", [{"title": 5}, {"text": None}, {"url": None}, {"text": ["x"]}])
def test_non_text_input_is_refused(kw):
    with pytest.raises(PortfolioError):
        put(empty(), **kw)


# --- reading and removing ---

def test_summaries_have_no_text_and_count_the_characters():
    data = empty()
    put(data, url="https://example.com/a", title="A", text="12345")
    put(data, url="https://example.com/b", title="", text="x" * 40)
    assert queue_summaries(data) == [
        {"id": 1, "url": "https://example.com/a", "title": "A", "saved_at": TODAY, "chars": 5},
        {"id": 2, "url": "https://example.com/b", "title": "", "saved_at": TODAY, "chars": 40},
    ]
    assert queue_summaries(empty()) == []


def test_item_returns_the_page_with_its_text_or_refuses_an_unknown_id():
    data = empty()
    put(data, text="the page")
    assert queue_item(data, 1)["text"] == "the page"
    with pytest.raises(PortfolioError, match="No queued page with ID 9."):
        queue_item(data, 9)
    with pytest.raises(PortfolioError, match="No queued page with ID 1."):
        queue_item(empty(), 1)


def test_remove_is_idempotent_and_the_key_stays_when_the_queue_empties():
    data = empty()
    put(data, url="https://example.com/a")
    put(data, url="https://example.com/b")
    assert queue_remove(data, 1) is True
    assert queue_remove(data, 1) is False  # already gone
    assert [i["id"] for i in items(data)] == [2]
    assert queue_remove(data, 2) is True
    assert data["queue"] == {"next_id": 3, "items": []}  # never dropped once made
    assert queue_remove(data, 2) is False
    assert queue_remove(empty(), 5) is False and "queue" not in empty()
    assert queue_summaries(data) == []
    validate(data)


def test_ids_are_never_reused_after_the_queue_empties_and_refills():
    data = empty()
    put(data, url="https://example.com/a")
    put(data, url="https://example.com/b")
    queue_remove(data, 1)
    queue_remove(data, 2)
    assert queue_summaries(data) == []
    again = put(data, url="https://example.com/c")
    assert again.entry["id"] == 3
    # a stale remove of an old ID (held from before) never hits the new page
    assert queue_remove(data, 1) is False and queue_remove(data, 2) is False
    assert [i["id"] for i in items(data)] == [3]
    with pytest.raises(PortfolioError, match="No queued page with ID 1."):
        queue_item(data, 1)


def test_ids_are_never_reused_while_pages_are_waiting():
    data = empty()
    for n in range(3):
        put(data, url=f"https://example.com/p/{n}")
    queue_remove(data, 2)
    queue_remove(data, 3)
    r = put(data, url="https://example.com/new")
    assert r.entry["id"] == 4
    assert [i["id"] for i in items(data)] == [1, 4]


# --- saved queues are read as they are (caps apply on write only) ---

def test_a_saved_queue_over_todays_caps_is_still_read():
    data = empty()
    for n in range(5):
        put(data, url=f"https://example.com/p/{n}", text="y" * 400)
    tight = replace(Q, items_max=2, text_max_chars=10, title_max_chars=1, url_max_chars=5)
    assert len(queue_summaries(data)) == 5 and queue_item(data, 5)["text"] == "y" * 400
    validate(data, replace(DEFAULT, queue=tight))
    with pytest.raises(PortfolioError):  # but nothing new is accepted
        put(data, url="https://example.com/new", cfg=replace(Q, items_max=2))


@pytest.mark.parametrize("bad", [
    [],  # not an object
    {"next_id": 1, "items": "x"},
    {"next_id": 0, "items": []},
    {"next_id": 2, "items": [{"id": 1, "url": 5, "text": "t"}]},
    {"next_id": 2, "items": [{"id": 1, "url": "https://e.com/", "text": 5}]},
    {"next_id": 2, "items": [{"id": 1, "url": "https://e.com/", "text": "t", "title": 3}]},
    {"next_id": 2, "items": [{"id": "1", "url": "https://e.com/", "text": "t"}]},
    {"next_id": 3, "items": [{"id": 1, "url": "https://e.com/", "text": "t"},
                             {"id": 1, "url": "https://e.com/2", "text": "t"}]},
    {"next_id": 2, "items": [{"id": 2, "url": "https://e.com/", "text": "t"}]},  # next_id not above every id
    {"next_id": 2, "items": ["x"]},
])
def test_a_hand_edited_bad_queue_shape_is_refused(bad):
    data = empty()
    data["queue"] = bad
    with pytest.raises(PortfolioError):
        validate(data)


# --- on both stores, through Actions ---

def _actions(kind, tmp_path):
    store = MemoryStore() if kind == "memory" else FileStore(tmp_path / "f", DEFAULT)
    return Actions(store, DEFAULT, today=lambda: TODAY)


@pytest.mark.parametrize("kind", ["memory", "file"])
def test_actions_add_list_item_remove(kind, tmp_path):
    a = _actions(kind, tmp_path)
    q = a.queue_add(URL, "Harbor", "Asking $1.1M")
    assert (q.count, q.replaced, q.truncated, q.already_saved) == (1, False, False, False)
    assert "Saved for Claude" in q.message and "1 page waiting" in q.message
    assert "Asking" not in q.message and "Harbor" not in q.message  # no page text echoed
    q = a.queue_add(URL + "?utm_x=1", "Harbor 2", "new")
    assert (q.count, q.replaced) == (1, True) and "already in the queue" in q.message.lower()
    assert a.queue_list() == [{"id": 1, "url": URL, "title": "Harbor 2", "saved_at": TODAY, "chars": 3}]
    assert a.queue_item(1)["text"] == "new"
    assert a.queue_remove(1) == "Removed queued page 1."
    assert a.queue_remove(1) == "Queued page 1 was already removed."
    assert a.queue_list() == []
    with pytest.raises(ActionError, match="No queued page with ID 1."):
        a.queue_item(1)


def test_file_store_keeps_the_queue_on_disk_and_it_loads_again(tmp_path):
    a = _actions("file", tmp_path)
    a.queue_add(URL, "t", "text")
    path = tmp_path / "f" / "portfolio.json"
    assert json.loads(path.read_text())["queue"]["items"][0]["text"] == "text"
    assert load(path, DEFAULT)["queue"]["next_id"] == 2


def test_actions_refusals_are_plain_and_save_nothing():
    a = _actions("memory", None)
    with pytest.raises(ActionError, match="^Not saved: .*http"):
        a.queue_add("javascript:alert(1)", "t", "text")
    with pytest.raises(ActionError, match="^Not saved: .*no page text"):
        a.queue_add(URL, "t", "  ")
    assert a.store.read() == empty()


def test_actions_full_message_is_exact_and_not_prefixed():
    cfg = replace(DEFAULT, queue=replace(Q, items_max=1))
    a = Actions(MemoryStore(), cfg, today=lambda: TODAY)
    a.queue_add(URL, "t", "text")
    with pytest.raises(ActionError) as e:
        a.queue_add("https://example.com/other", "t", "text")
    assert str(e.value) == ('The queue is full (1 pages waiting). In Claude on your Mac, ask: '
                            '"Screen my Equanta queue." Or remove some on your dashboard.')
    assert "/tabs" not in str(e.value)
    assert not e.value.conflict


def test_actions_reports_truncation_and_a_saved_listing():
    cfg = replace(DEFAULT, queue=replace(Q, text_max_chars=20))
    a = Actions(MemoryStore(), cfg, today=lambda: TODAY)
    with a.store.change() as data:
        add(data, FIELDS, source_url=URL, today=TODAY)
    q = a.queue_add(URL, "t", "word " * 30)
    assert q.truncated and q.already_saved
    assert "20 characters" in q.message and "Already saved as #1, Claude will re-check it" in q.message
