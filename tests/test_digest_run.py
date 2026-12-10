"""The weekly email's run: who gets it, once a week, the mail provider call, the cron door, the switch."""

import copy
import datetime
import io
import json
import logging
import urllib.error

import pytest

from conftest import DEFAULT, SPEC
from equanta import portfolio
from equanta.store import ConflictError, MemoryStore
from equanta.web import digest_run
from equanta.web.auth import AuthError, MemoryAuth
from equanta.web.digest_run import DIGEST_PATH, DigestRunner, MemoryDigestStore, iso_week, make_digest_app
from equanta.web.early_access import MemoryDoNotEmail, MemoryEarlyAccess
from equanta.web.keys import MemoryKeyStore
from equanta.web.mail import MailError, MemoryMailer, ResendMailer, compose_digest
from equanta.web.server import make_server_app, route
from equanta.web.supabase import RestError, SupabaseDigest
from equanta.web.usage import MemoryUsage
from equanta.web.used_once import MemoryUsedOnce
from test_web_site import EMAIL, PASSWORD, Env, fake_views
from test_web_supabase import FakeRest

TODAY = "2026-12-09"  # Wednesday of ISO week 50
WEEK = "2026-W50"
ORIGIN = "https://site.test"
SECRET = "cron-secret-value-0123456789"
KEY = "re_secret_key_value_123"
CFG = SPEC


def fresh_doc(name="Fresh Co"):
    d = portfolio.empty()
    portfolio.add(d, {"name": name, "asking_price": "600000", "revenue": "1500000", "sde": "200000"},
                  source_url="https://example.test/l/1", today="2026-12-08")
    return d


def store_with(doc):
    s = MemoryStore()
    with s.change() as data:
        data.clear()
        data.update(copy.deepcopy(doc))
    return s


class World:
    """A runner with its parts in view."""

    def __init__(self, accounts=None, **over):
        self.accounts = accounts if accounts is not None else {"alice": ("alice@mail.test", fresh_doc())}
        self.digest = MemoryDigestStore()
        for uid in self.accounts:
            self.digest.set_on(uid, True)
        self.mailer = over.pop("mailer", MemoryMailer())
        self.stores = {uid: store_with(doc) for uid, (_, doc) in self.accounts.items()}
        self.today = TODAY
        self.allowed = over.pop("allowed", set(self.accounts))
        self.cfg = over.pop("cfg", CFG)
        self.runner = DigestRunner(
            self.cfg, self.digest, self.mailer, lambda uid: self.stores[uid],
            allows=lambda uid: uid in self.allowed,
            email_for=over.pop("email_for", lambda uid: self.accounts[uid][0]),
            origin=over.pop("origin", ORIGIN), today=lambda: self.today)
        assert not over

    def run(self):
        return self.runner.run()


# --- the week ---

def test_iso_week_labels():
    assert iso_week(datetime.date(2026, 12, 9)) == "2026-W50"
    assert iso_week(datetime.date(2026, 12, 31)) == "2026-W53"
    assert iso_week(datetime.date(2027, 1, 1)) == "2026-W53"  # the same ISO week across New Year
    assert iso_week(datetime.date(2027, 1, 4)) == "2027-W01"


# --- who gets it and what goes out ---

def test_an_account_with_the_email_on_gets_one_message_at_its_own_sign_in_address():
    w = World()
    result = w.run()
    assert (result.status, result.sent, result.skipped, result.failed, result.week) == ("ok", 1, 0, 0, WEEK)
    (msg,) = w.mailer.sent
    assert msg["To"] == "alice@mail.test"  # the one address, no Cc or Bcc
    assert msg["Cc"] is None and msg["Bcc"] is None and msg["Reply-To"] is None
    assert msg["From"] == CFG.digest.from_address
    assert msg["Subject"] == "Equanta: 1 new"
    plain, html = msg.get_body(("plain",)).get_content(), msg.get_body(("html",)).get_content()
    assert "Fresh Co" in plain and "Fresh Co" in html
    assert w.mailer.keys == [f"digest/alice/{WEEK}"]


def test_an_account_with_the_email_off_gets_nothing():
    w = World()
    w.digest.set_on("alice", False)
    assert w.run().sent == 0 and w.mailer.sent == []


def test_the_email_is_off_until_turned_on():
    assert MemoryDigestStore().is_on("anyone") is False


def test_once_a_week_a_repeat_run_does_not_send_again():
    w = World()
    assert w.run().sent == 1
    again = w.run()
    assert again.sent == 0 and len(w.mailer.sent) == 1
    w.today = "2026-12-28"  # a later ISO week (W53): the listing was already in the last email, so nothing is new
    assert w.run().sent == 0
    with w.stores["alice"].change() as data:
        data["listings"][0]["added"] = "2026-12-27"
    w.today = "2027-01-04"  # W01 of 2027
    assert w.run().sent == 1 and w.mailer.keys[-1] == "digest/alice/2027-W01"


def test_a_retry_the_same_week_after_a_failed_send_goes_out():
    class Flaky(MemoryMailer):
        fail = True

        def send(self, message, idempotency_key=None):
            if self.fail:
                raise MailError("The mail provider refused the message (status 500).")
            super().send(message, idempotency_key)

    w = World(mailer=Flaky())
    first = w.run()
    assert (first.sent, first.failed) == (0, 1)
    assert w.digest.due(WEEK) == ["alice"]  # the week was not recorded
    w.mailer.fail = False
    assert w.run().sent == 1 and w.digest.due(WEEK) == []


def test_a_failed_monday_is_retried_on_the_daily_run_inside_the_same_week():
    class Flaky(MemoryMailer):
        fail = True

        def send(self, message, idempotency_key=None):
            if self.fail:
                raise MailError("The mail provider could not be reached (URLError).")
            super().send(message, idempotency_key)

    w = World(mailer=Flaky())
    with w.stores["alice"].change() as data:
        data["listings"][0]["added"] = "2026-12-06"
    w.today = "2026-12-07"  # Monday
    assert (w.run().sent, w.run().failed) == (0, 1)  # two runs the same day: both fail, nothing recorded
    w.mailer.fail = False
    w.today = "2026-12-08"  # Tuesday, same ISO week
    result = w.run()
    assert (result.week, result.sent) == (WEEK, 1)
    assert w.mailer.keys == [f"digest/alice/{WEEK}"]
    w.today = "2026-12-09"
    assert w.run().sent == 0 and len(w.mailer.sent) == 1  # sent for the week: Wednesday does nothing
    assert w.digest.last_sent("alice") == "2026-12-08"


def test_the_week_is_recorded_only_after_the_send_worked_and_a_record_failure_is_a_failure():
    w = World()

    real = w.digest.record

    def boom(uid, week, state, day):
        raise RestError(500, "XX000")

    w.digest.record = boom
    result = w.run()
    assert (result.sent, result.failed) == (0, 1)
    w.digest.record = real
    w.today = "2026-12-10"  # the next day's run sends again, with the same idempotency key
    assert w.run().sent == 1
    assert w.mailer.keys == [f"digest/alice/{WEEK}", f"digest/alice/{WEEK}"]
    assert w.run().sent == 0 and len(w.mailer.sent) == 2


def test_a_week_with_nothing_to_say_sends_nothing_and_is_recorded_as_empty():
    quiet = portfolio.empty()
    w = World({"alice": ("alice@mail.test", quiet)})
    result = w.run()
    assert (result.sent, result.skipped) == (0, 1) and w.mailer.sent == []
    assert w.digest.due(WEEK) == []  # done for the week: not looked at again
    assert w.digest.last_sent("alice") == ""  # an empty week is not an email, so it does not move the window
    assert w.run().skipped == 0


def test_empty_accounts_do_not_hold_cap_slots_after_their_first_look():
    from dataclasses import replace
    cfg = replace(CFG, digest=replace(CFG.digest, max_per_run=1))
    w = World({"a": ("a@mail.test", portfolio.empty()), "b": ("b@mail.test", fresh_doc("B Co"))}, cfg=cfg)
    first = w.run()
    assert (first.skipped, first.sent, first.more) == (1, 0, 1)  # a is empty, b waits for the next run
    second = w.run()
    assert (second.sent, second.more) == (1, 0)
    assert w.run().sent == 0 and [m["To"] for m in w.mailer.sent] == ["b@mail.test"]


def test_an_item_dated_on_the_first_send_day_appears_only_in_the_second_email():
    w = World()
    with w.stores["alice"].change() as data:
        data["listings"][0]["added"] = "2026-12-06"  # Fresh Co: the day before the first send
        portfolio.add(data, {"name": "Send Day Co", "asking_price": "1"}, source_url="https://example.test/l/2",
                      today="2026-12-07")  # dated on the first send day
    w.today = "2026-12-07"
    assert w.run().sent == 1 and w.digest.last_sent("alice") == "2026-12-07"
    with w.stores["alice"].change() as data:
        portfolio.add(data, {"name": "Next Day Co", "asking_price": "2"}, source_url="https://example.test/l/3",
                      today="2026-12-08")
        portfolio.add(data, {"name": "Second Send Day Co", "asking_price": "3"}, source_url="https://example.test/l/4",
                      today="2026-12-14")
    w.today = "2026-12-14"
    assert w.run().sent == 1
    first, second = (m.get_body(("plain",)).get_content() for m in w.mailer.sent)
    assert "Fresh Co" in first and "Send Day Co" not in first
    assert "Send Day Co" in second and "Next Day Co" in second  # each date lands in exactly one email
    assert "Fresh Co" not in second and "Second Send Day Co" not in second  # today's items wait for the third


def test_accounts_are_handled_one_by_one_and_one_bad_account_does_not_stop_the_rest():
    w = World({"alice": ("alice@mail.test", fresh_doc("A Co")), "bob": ("bob@mail.test", fresh_doc("B Co")),
               "cy": ("cy@mail.test", fresh_doc("C Co"))})

    def read_fails():
        raise RestError(502, "XX000")

    w.stores["bob"].read = read_fails
    result = w.run()
    assert (result.sent, result.failed) == (2, 1)
    assert sorted(m["To"] for m in w.mailer.sent) == ["alice@mail.test", "cy@mail.test"]
    # each person's mail holds only their own listings
    by = {m["To"]: m.get_body(("plain",)).get_content() for m in w.mailer.sent}
    assert "A Co" in by["alice@mail.test"] and "B Co" not in by["alice@mail.test"] and "C Co" not in by["alice@mail.test"]


def test_an_account_off_the_allow_list_gets_nothing():
    w = World(allowed=set())
    result = w.run()
    assert (result.sent, result.skipped) == (0, 1) and w.mailer.sent == []


def test_an_account_with_no_address_gets_nothing():
    for lookup in (lambda uid: None, lambda uid: ""):
        w = World(email_for=lookup)
        assert (w.run().sent, w.mailer.sent) == (0, [])
    w = World(email_for=None)
    assert w.run().sent == 0


def test_a_skipped_account_gets_one_empty_row_and_is_not_retried_that_week():
    for kind in ("not allowed", "no address"):
        w = World(allowed=set()) if kind == "not allowed" else World(email_for=lambda uid: "")
        assert w.run().skipped == 1
        assert w.digest._sent == {("alice", WEEK): (digest_run.EMPTY, TODAY)}, kind  # ids, week, state, date only
        assert w.digest.last_sent("alice") == ""  # an empty row never moves the window
        assert w.digest.due(WEEK) == []
        w.allowed = {"alice"}  # even if the account is fixed, it waits for next week
        w.today = "2026-12-10"
        assert (w.run().skipped, w.run().sent, w.mailer.sent) == (0, 0, []), kind
    w.today = "2026-12-14"  # Monday of the next week: looked at again
    assert w.run().skipped == 1 and w.digest._sent[("alice", "2026-W51")][0] == digest_run.EMPTY


def test_a_deleted_account_is_skipped_and_nothing_is_written_for_it():
    # email_for says there is no such sign-in user (None): no mail and no digest_sent row, allowed or not
    for allowed in (None, set()):
        w = World(email_for=lambda uid: None) if allowed is None else World(email_for=lambda uid: None, allowed=set())
        result = w.run()
        assert (result.sent, result.skipped, result.failed) == (0, 1, 0)
        assert w.digest._sent == {} and w.mailer.sent == []


def test_a_deleted_account_does_not_hold_back_the_others_or_write_rows():
    accounts = {"alice": ("alice@mail.test", fresh_doc()), "ghost": ("ghost@mail.test", fresh_doc())}
    w = World(accounts=accounts, email_for=lambda uid: accounts[uid][0] if uid == "alice" else None)
    result = w.run()
    assert (result.sent, result.skipped) == (1, 1)
    assert set(k[0] for k in w.digest._sent) == {"alice"}


def test_a_skipped_account_does_not_move_an_earlier_sent_window():
    w = World()
    assert w.run().sent == 1 and w.digest.last_sent("alice") == TODAY
    w.allowed = set()
    w.today = "2026-12-14"
    assert w.run().skipped == 1
    assert w.digest._sent[("alice", "2026-W51")] == (digest_run.EMPTY, "2026-12-14")
    assert w.digest.last_sent("alice") == TODAY  # windows count from the latest 'sent' date only


def test_skipped_accounts_do_not_hold_cap_slots_after_their_first_look():
    from dataclasses import replace
    cfg = replace(CFG, digest=replace(CFG.digest, max_per_run=1))
    w = World({"a": ("a@mail.test", fresh_doc("A Co")), "b": ("b@mail.test", fresh_doc("B Co"))}, cfg=cfg,
              allowed={"b"})
    first = w.run()
    assert (first.skipped, first.sent, first.more) == (1, 0, 1)  # a is not allowed, b waits
    second = w.run()
    assert (second.sent, second.skipped, second.more) == (1, 0, 0)  # a does not take the slot again
    assert [m["To"] for m in w.mailer.sent] == ["b@mail.test"]


def test_a_failed_recording_of_a_skipped_account_is_harmless_and_logs_no_address(caplog):
    w = World(allowed=set())

    def broken(*args):
        raise RestError(502, "XX000")

    w.digest.record = broken
    with caplog.at_level(logging.INFO):
        assert w.run().skipped == 1
    assert "alice" not in caplog.text and "@" not in caplog.text


def test_a_sign_in_lookup_that_fails_is_a_failure_to_retry_not_a_skip():
    def down(uid):
        raise AuthError(503)

    w = World(email_for=down)
    result = w.run()
    assert (result.sent, result.failed) == (0, 1)


def test_the_run_is_capped_and_says_how_many_are_left():
    from dataclasses import replace
    cfg = replace(CFG, digest=replace(CFG.digest, max_per_run=2))
    w = World({f"u{n}": (f"u{n}@mail.test", fresh_doc(f"Co {n}")) for n in range(5)}, cfg=cfg)
    result = w.run()
    assert (result.sent, result.more) == (2, 3)
    assert w.run().sent == 2  # the next run carries on with the rest
    assert w.run().sent == 1 and w.run().sent == 0


def test_no_address_or_listing_text_is_logged(caplog):
    caplog.set_level(logging.DEBUG)
    w = World()
    w.run()

    def down(uid):
        raise AuthError(503)

    w2 = World(email_for=down)
    w2.run()
    text = caplog.text
    assert "alice@mail.test" not in text and "Fresh Co" not in text and "alice" not in text.replace("Alice", "")


# --- not configured ---

def test_without_a_mail_key_nothing_is_sent_and_it_says_not_configured(caplog):
    caplog.set_level(logging.INFO)
    mailer = ResendMailer(None, CFG.digest.api_url, 5, 256, opener=_Opener())  # an opener with no replies: any call fails
    w = World(mailer=mailer)
    result = w.run()
    assert result.status == "not configured" and result.sent == 0
    assert w.digest.due(WEEK) == ["alice"]  # nothing recorded
    assert "not configured" in caplog.text


def test_without_a_secure_site_address_nothing_is_sent():
    for origin in ("", "http://site.test", "https://site.test/path"):
        w = World(origin=origin)
        assert w.run().status == "not configured" and w.mailer.sent == []


# --- the mail provider call ---

class _Opener:
    def __init__(self, *replies):
        self.replies = list(replies)
        self.calls = []

    def open(self, req, timeout=None):
        self.calls.append((req, timeout))
        r = self.replies.pop(0)
        if isinstance(r, BaseException):
            raise r

        class Resp:
            def read(self, n=-1):
                return r

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        return Resp()


def _http_error(status, body=b'{"message":"nope"}'):
    return urllib.error.HTTPError("https://api.resend.com/emails", status, "msg", {}, io.BytesIO(body))


def _message(to="alice@mail.test"):
    return compose_digest(to, "Equanta: 1 new", "plain body", "<p>html body</p>", from_address=CFG.digest.from_address)


def _resend(*replies, key=KEY):
    opener = _Opener(*replies)
    return ResendMailer(key, CFG.digest.api_url, CFG.digest.send_timeout_seconds,
                        CFG.digest.idempotency_max_chars, opener=opener), opener


def test_resend_gets_one_post_with_the_documented_headers_and_body():
    mailer, opener = _resend(b'{"id":"abc"}')
    mailer.send(_message(), "digest/alice/2026-W50")
    ((req, timeout),) = opener.calls
    assert req.full_url == "https://api.resend.com/emails" and req.get_method() == "POST"
    assert timeout == CFG.digest.send_timeout_seconds
    headers = {k.lower(): v for k, v in req.header_items()}
    assert headers["authorization"] == f"Bearer {KEY}"
    assert headers["content-type"] == "application/json"
    assert headers["idempotency-key"] == "digest/alice/2026-W50"
    assert headers["user-agent"] == "equanta-digest"
    body = json.loads(req.data)
    assert body == {"from": CFG.digest.from_address, "to": ["alice@mail.test"], "subject": "Equanta: 1 new",
                    "text": "plain body\n", "html": "<p>html body</p>\n"}


def test_resend_without_a_key_is_not_configured_and_makes_no_call():
    mailer, opener = _resend(key=None)
    assert mailer.configured is False
    with pytest.raises(MailError, match="not configured"):
        mailer.send(_message())
    assert opener.calls == []
    assert ResendMailer("   ", CFG.digest.api_url, 5, 256).configured is False
    assert ResendMailer(KEY, CFG.digest.api_url, 5, 256).configured is True


def test_resend_errors_say_the_status_only_never_the_key_or_the_address():
    mailer, _ = _resend(_http_error(422, b'{"message":"bad alice@mail.test ' + KEY.encode() + b'"}'))
    with pytest.raises(MailError) as info:
        mailer.send(_message())
    text = str(info.value) + repr(info.value) + repr(info.value.args)
    assert "422" in text and KEY not in text and "alice@mail.test" not in text and "bad" not in text
    mailer, _ = _resend(urllib.error.URLError(OSError("could not reach alice@mail.test with " + KEY)))
    with pytest.raises(MailError) as info:
        mailer.send(_message())
    text = str(info.value) + repr(info.value)
    assert KEY not in text and "alice@mail.test" not in text and "OSError" in text
    mailer, _ = _resend(TimeoutError("took too long for alice@mail.test"))
    with pytest.raises(MailError) as info:
        mailer.send(_message())
    assert "alice@mail.test" not in str(info.value)


def test_resend_key_and_address_must_be_well_formed():
    with pytest.raises(ValueError):
        ResendMailer("bad key\nvalue", CFG.digest.api_url, 5, 256)
    for url in ("http://api.resend.com/emails", "api.resend.com/emails", ""):
        with pytest.raises(ValueError):
            ResendMailer(KEY, url, 5, 256)


def test_the_idempotency_key_is_checked_and_optional():
    mailer, opener = _resend(b"{}", b"{}")
    mailer.send(_message())
    assert "Idempotency-key" not in dict(opener.calls[0][0].header_items())
    for bad in ("", "x" * (CFG.digest.idempotency_max_chars + 1), "a\nb", "ä"):
        with pytest.raises(MailError):
            mailer.send(_message(), bad)
    mailer.send(_message(), "x" * CFG.digest.idempotency_max_chars)
    assert len(opener.calls) == 2


def test_the_mail_provider_never_follows_a_redirect_or_uses_a_proxy():
    mailer = ResendMailer(KEY, CFG.digest.api_url, 5, 256)
    assert "_NoRedirect" in [type(h).__name__ for h in mailer._opener.handlers]
    # the opener is the same one the database calls use, which also ignores proxy settings (test_no_proxy.py)
    from equanta.web import supabase
    assert type(mailer._opener) is type(supabase.make_opener())


def test_a_message_cannot_be_composed_for_anything_but_one_plain_address():
    for bad in ("a@b.test, c@d.test", "a@b.test\nBcc: x@y.test", "<a@b.test>", "", "no-at-sign"):
        with pytest.raises(MailError):
            compose_digest(bad, "Subject", "t", "<p>h</p>", from_address="digest@equanta.co")
    with pytest.raises(MailError):
        compose_digest("a@b.test", "Sub\nject", "t", "<p>h</p>", from_address="digest@equanta.co")
    with pytest.raises(MailError):
        compose_digest("a@b.test", "Subject", "t", "<p>h</p>", from_address="a@b.test, c@d.test")


# --- the cron door ---

class StubRunner:
    def __init__(self, result=None, error=None):
        self.calls = 0
        self.result = result or digest_run.RunResult("ok", WEEK, sent=1)
        self.error = error

    def run(self):
        self.calls += 1
        if self.error:
            raise self.error
        return self.result


def door(app, method="GET", auth=None, path=DIGEST_PATH):
    environ = {"REQUEST_METHOD": method, "PATH_INFO": path, "QUERY_STRING": "", "wsgi.input": io.BytesIO(b""),
               "CONTENT_LENGTH": "0"}
    if auth is not None:
        environ["HTTP_AUTHORIZATION"] = auth
    seen = {}

    def start(status, headers):
        seen["status"], seen["headers"] = int(status.split()[0]), dict(headers)

    body = b"".join(app(environ, start))
    return seen["status"], seen["headers"], json.loads(body) if body else {}


@pytest.mark.parametrize("auth", [None, "", "Bearer", "Bearer ", f"Bearer {SECRET}x", f"Bearer {SECRET[:-1]}",
                                  f"bearer {SECRET}", SECRET, f"Basic {SECRET}", f"Bearer  {SECRET}", "Bearer wrong",
                                  "Bearer éé", f"Bearer {SECRET} "])
def test_without_the_right_secret_the_run_answers_401_and_does_not_run(auth):
    runner = StubRunner()
    status, headers, body = door(make_digest_app(runner, SECRET), auth=auth)
    assert status == 401 and body == {"error": "Not allowed."} and runner.calls == 0
    assert headers["Cache-Control"] == "no-store"


@pytest.mark.parametrize("auth", [None, "", "Bearer", "Bearer ", "Bearer null", "Bearer undefined", "Bearer x"])
def test_with_no_secret_set_the_run_always_answers_401(auth):
    runner = StubRunner()
    for secret in ("", None):
        assert door(make_digest_app(runner, secret), auth=auth)[0] == 401
    assert runner.calls == 0


def test_the_right_secret_runs_once_and_replies_with_counts_only():
    runner = StubRunner(digest_run.RunResult("ok", WEEK, sent=2, skipped=1))
    status, _, body = door(make_digest_app(runner, SECRET), auth=f"Bearer {SECRET}")
    assert status == 200 and runner.calls == 1
    assert (body["status"], body["week"], body["sent"], body["skipped"], body["failed"]) == ("ok", WEEK, 2, 1, 0)
    assert not any("@" in str(v) for v in body.values())


def test_the_secret_is_compared_in_constant_time(monkeypatch):
    seen = []
    real = digest_run.hmac.compare_digest
    monkeypatch.setattr(digest_run.hmac, "compare_digest", lambda a, b: seen.append((a, b)) or real(a, b))
    door(make_digest_app(StubRunner(), SECRET), auth="Bearer wrong")
    assert seen and all(isinstance(a, bytes) and isinstance(b, bytes) for a, b in seen)


def test_only_get_is_allowed_and_a_post_never_runs():
    runner = StubRunner()
    for method in ("POST", "PUT", "DELETE", "HEAD"):
        status, headers, _ = door(make_digest_app(runner, SECRET), method=method, auth=f"Bearer {SECRET}")
        assert status == 405 and headers["Allow"] == "GET"
    assert runner.calls == 0


def test_failures_answer_502_and_are_counted_as_server_errors():
    from equanta.web.counters import MemoryCounterStore, SiteCounters
    counters = SiteCounters(MemoryCounterStore(), 13)
    status, _, body = door(make_digest_app(StubRunner(digest_run.RunResult("ok", WEEK, sent=1, failed=1)),
                                           SECRET, counters), auth=f"Bearer {SECRET}")
    assert status == 502 and body["failed"] == 1 and body["sent"] == 1
    status, _, body = door(make_digest_app(StubRunner(error=RestError(500, "XX000")), SECRET, counters),
                           auth=f"Bearer {SECRET}")
    assert status == 502 and "XX000" not in json.dumps(body) and "error" in body


def test_not_configured_is_a_plain_200_with_nothing_sent():
    w = World(mailer=ResendMailer(None, CFG.digest.api_url, 5, 256))
    status, _, body = door(make_digest_app(w.runner, SECRET), auth=f"Bearer {SECRET}")
    assert status == 200 and body["status"] == "not configured" and body["sent"] == 0


def test_the_route_sends_only_the_run_to_the_digest_door():
    hit = []

    def make(name):
        def app(environ, start_response):
            hit.append(name)
            start_response("200 OK", [])
            return [b""]
        return app

    app = route(make("api"), make("site"), make("digest"))
    for path, who in [(DIGEST_PATH, "digest"), ("/api/listings", "api"), ("/api/digest", "api"),
                      ("/api/digest/run/", "api"), ("/api/digest/runx", "api"), ("/digest/run", "site")]:
        hit.clear()
        door(app, path=path)
        assert hit == [who], path


# --- the whole app ---

def whole_app(mailer, store, doc, secret=SECRET):
    stores = {"alice": store_with(doc)}
    return make_server_app(
        DEFAULT, lambda uid: stores.setdefault(uid, MemoryStore()), MemoryAuth(EMAIL, PASSWORD, user_id="alice", ttl_seconds=100),
        MemoryKeyStore(), MemoryUsage(), None, mailer=mailer, cron_secret=secret,
        secret=b"s" * 32, secure_cookies=True, public_origin=ORIGIN, allowed_users=[EMAIL], owners=[EMAIL],
        early_access=MemoryEarlyAccess(10), do_not_email=MemoryDoNotEmail(), used_once=MemoryUsedOnce(10, lambda: 0.0),
        today=lambda: TODAY, digest_store=store)


def test_the_whole_app_serves_the_run_only_to_the_scheduler():
    store, mailer = MemoryDigestStore(), MemoryMailer()
    store.set_on("alice", True)
    app = whole_app(mailer, store, fresh_doc())
    assert door(app)[0] == 401 and door(app, auth="Bearer nope")[0] == 401 and mailer.sent == []
    status, _, body = door(app, auth=f"Bearer {SECRET}")
    assert status == 200 and body["sent"] == 1
    (msg,) = mailer.sent
    assert msg["To"] == EMAIL  # the address the account signs in with, looked up by the server
    assert f"{ORIGIN}/listing/1" in msg.get_body(("plain",)).get_content()
    assert door(app, auth=f"Bearer {SECRET}")[2]["sent"] == 0  # once a week
    assert len(mailer.sent) == 1


def test_the_whole_app_with_no_mailer_says_not_configured():
    store = MemoryDigestStore()
    store.set_on("alice", True)
    app = whole_app(None, store, fresh_doc())
    status, _, body = door(app, auth=f"Bearer {SECRET}")
    assert status == 200 and body["status"] == "not configured" and store.due(WEEK) == ["alice"]


def test_the_whole_app_with_no_cron_secret_answers_401_to_everyone():
    store, mailer = MemoryDigestStore(), MemoryMailer()
    store.set_on("alice", True)
    app = whole_app(mailer, store, fresh_doc(), secret="")
    assert door(app, auth="Bearer ")[0] == 401 and door(app)[0] == 401 and mailer.sent == []


def test_an_account_with_no_sign_in_user_is_skipped_and_the_rest_are_mailed():
    store, mailer = MemoryDigestStore(), MemoryMailer()
    store.set_on("alice", True)
    store.set_on("ghost", True)  # no such sign-in user: no address, so no mail
    app = whole_app(mailer, store, fresh_doc())
    status, _, body = door(app, auth=f"Bearer {SECRET}")
    assert body["sent"] == 1 and body["skipped"] == 1


# --- the stored switch (Supabase) ---

class DigestRest(FakeRest):
    PRIMARY = {**FakeRest.PRIMARY, "digest_prefs": ("user_id",), "digest_sent": ("user_id", "week")}

    @staticmethod
    def _match(row, query):
        # PostgREST writes a true flag as eq.true
        return FakeRest._match({k: str(v).lower() if isinstance(v, bool) else v for k, v in row.items()}, query)

    def request(self, method, table, query, body=None, prefer=None):
        if method == "GET" and query.get("order", "").endswith(".desc"):  # the fake only sorts upward
            self.calls.append((method, table, dict(query), None, prefer))  # as asked, order and limit included
            col = query["order"].split(".")[0]
            rest = {k: v for k, v in query.items() if k not in ("order", "limit")}
            rows = sorted(super().request(method, table, rest, body, prefer), key=lambda r: r.get(col) or "", reverse=True)
            return rows[: int(query["limit"])] if "limit" in query else rows
        if method == "POST" and table == "digest_prefs" and prefer and "merge-duplicates" in prefer:
            self.calls.append((method, table, dict(query), copy.deepcopy(body), prefer))
            for r in self.tables[table]:
                if r["user_id"] == body["user_id"]:
                    r.update(body)
                    return []
            self.tables[table].append(copy.deepcopy(body))
            return []
        return super().request(method, table, query, body, prefer)


def test_supabase_switch_is_off_by_default_and_saves_on_and_off():
    rest = DigestRest()
    db = SupabaseDigest(rest, 100)
    assert db.is_on("alice") is False
    db.set_on("alice", True)
    assert db.is_on("alice") is True and db.is_on("bob") is False
    db.set_on("alice", False)
    assert db.is_on("alice") is False
    assert len(rest.tables["digest_prefs"]) == 1
    post = [c for c in rest.calls if c[0] == "POST"]
    assert all(set(c[3]) == {"user_id", "enabled"} for c in post)  # an id and a flag: nothing else is stored


def test_supabase_due_lists_accounts_that_are_on_and_not_yet_sent_this_week():
    rest = DigestRest()
    db = SupabaseDigest(rest, 2)
    for uid in ("c", "a", "b", "off"):
        db.set_on(uid, uid != "off")
    assert db.due(WEEK) == ["a", "b", "c"]
    db.record("b", WEEK, "sent", "2026-12-07")
    db.record("b", WEEK, "sent", "2026-12-09")  # a repeat keeps the first record and is not an error
    db.record("a", WEEK, "empty", "2026-12-07")
    assert db.due(WEEK) == ["c"]  # sent or empty: done for the week
    assert db.due("2026-W51") == ["a", "b", "c"]
    assert [(r["user_id"], r["state"], r["sent_on"]) for r in rest.tables["digest_sent"]] == [
        ("b", "sent", "2026-12-07"), ("a", "empty", "2026-12-07")]


def test_supabase_last_sent_is_the_latest_sent_date_and_ignores_empty_weeks():
    rest = DigestRest()
    db = SupabaseDigest(rest, 10)
    assert db.last_sent("alice") == ""
    db.record("alice", "2026-W49", "sent", "2026-12-02")
    db.record("alice", "2026-W50", "sent", "2026-12-07")
    db.record("alice", "2026-W51", "empty", "2026-12-14")
    db.record("bob", "2026-W51", "sent", "2026-12-14")
    assert db.last_sent("alice") == "2026-12-07" and db.last_sent("bob") == "2026-12-14"
    assert db.last_sent("nobody") == ""
    get = [c for c in rest.calls if c[0] == "GET" and c[1] == "digest_sent" and "order" in c[2]][-1]
    assert get[2]["state"] == "eq.sent" and get[2]["order"] == "sent_on.desc" and get[2]["limit"] == "1"
    post = [c for c in rest.calls if c[0] == "POST" and c[1] == "digest_sent"]
    assert all(set(c[3]) == {"user_id", "week", "state", "sent_on"} for c in post)  # no address, no listing text


def test_supabase_due_reads_every_page_even_when_the_database_caps_replies():
    rest = DigestRest()
    rest.max_rows = 1
    db = SupabaseDigest(rest, 5)
    for n in range(4):
        db.set_on(f"u{n}", True)
    assert db.due(WEEK) == ["u0", "u1", "u2", "u3"]


def test_supabase_delete_user_clears_only_that_account_in_both_tables():
    rest = DigestRest()
    db = SupabaseDigest(rest, 100)
    for uid in ("alice", "bob"):
        db.set_on(uid, True)
        db.record(uid, WEEK, "sent", "2026-12-07")
    rest.calls.clear()
    db.delete_user("alice")
    db.delete_user("alice")  # safe to repeat
    assert [r["user_id"] for r in rest.tables["digest_prefs"]] == ["bob"]
    assert [r["user_id"] for r in rest.tables["digest_sent"]] == ["bob"]
    assert all(c[2] == {"user_id": "eq.alice"} for c in rest.calls if c[0] == "DELETE")


@pytest.mark.parametrize("status, code", [(404, "PGRST205"), (404, None), (400, "PGRST205")])
def test_supabase_delete_user_treats_a_missing_table_as_nothing_to_delete(status, code):
    class NoTables:
        calls = []

        def request(self, method, table, query, body=None, prefer=None):
            self.calls.append(table)
            raise RestError(status, code)

    rest = NoTables()
    SupabaseDigest(rest, 10).delete_user("alice")  # no error
    assert rest.calls == ["digest_prefs", "digest_sent"]  # and the second table was still tried


def test_supabase_delete_user_still_raises_for_other_errors():
    class Down:
        def request(self, *a, **k):
            raise RestError(500, "XX000")

    with pytest.raises(RestError):
        SupabaseDigest(Down(), 10).delete_user("alice")


def test_a_database_error_does_not_reveal_anything_but_status_and_code():
    class Down:
        def request(self, *a, **k):
            raise RestError(503, "PGRST000")

    for call in (lambda d: d.is_on("alice"), lambda d: d.set_on("alice", True), lambda d: d.due(WEEK)):
        with pytest.raises(RestError) as info:
            call(SupabaseDigest(Down(), 10))
        assert "alice" not in str(info.value)


# --- the Settings switch ---

def real_settings_env(**kw):
    from equanta.web.views import settings
    return Env(views=fake_views(settings=settings.render), **kw)


def weekly_block(body):
    start = body.index('id="weekly"')
    return body[start: body.index("</section>", start)]


def test_settings_shows_the_weekly_email_off_by_default_with_its_own_form():
    me = real_settings_env().signed_in()
    r = me.get("/settings")
    block = weekly_block(r.body)
    assert "Weekly email" in block and "is <strong>off</strong>" in block
    assert 'class="weeklyform" method="post" action="/settings/weekly-email#weekly"' in block
    assert 'name="weekly" value="on"' in block and 'value="off"' not in block
    assert f'name="csrf" value="{r.csrf()}"' in block
    assert 'href="#weekly"' in r.body  # the section nav links to it


def test_turning_it_on_and_off_saves_server_side_for_this_account_only():
    store = MemoryDigestStore()
    env = real_settings_env(digest_store=store)
    me = env.signed_in()
    r = me.post("/settings/weekly-email", {"weekly": "on"})
    assert (r.status, r.location) == (303, "/settings?done=weekly_on#weekly")
    assert store.is_on("alice") and not store.is_on("bob")
    page = me.follow(r)
    assert "is <strong>on</strong>" in weekly_block(page.body) and 'name="weekly" value="off"' in page.body
    assert "weekly email is on" in page.body
    r = me.post("/settings/weekly-email", {"weekly": "off"})
    assert r.location == "/settings?done=weekly_off#weekly" and not store.is_on("alice")
    assert "weekly email is off" in me.follow(r).body


def test_the_switch_needs_a_signed_in_user_and_a_good_csrf_value():
    store = MemoryDigestStore()
    env = real_settings_env(digest_store=store)
    anon = env.browser()
    r = anon.post("/settings/weekly-email", {"weekly": "on"})
    assert (r.status, r.location) == (303, "/signin") and not store.is_on("alice")
    me = env.signed_in()
    assert me.post("/settings/weekly-email", {"weekly": "on"}, csrf=None).status == 403
    assert me.post("/settings/weekly-email", {"weekly": "on"}, csrf="0" * 32).status == 403
    assert me.post("/settings/weekly-email", {"weekly": "on"}, headers={"Origin": "https://evil.test"}).status == 403
    assert not store.is_on("alice")
    assert me.get("/settings/weekly-email").status == 405  # a link or a prefetch cannot flip it


@pytest.mark.parametrize("value", ["", "yes", "ON", "true", "1", "on off", "on\x00"])
def test_a_choice_that_is_not_on_or_off_changes_nothing(value):
    store = MemoryDigestStore()
    env = real_settings_env(digest_store=store)
    me = env.signed_in()
    r = me.post("/settings/weekly-email", {"weekly": value})
    assert r.status == 400 and "Use one of the buttons" in r.body and not store.is_on("alice")
    assert me.post("/settings/weekly-email", {}).status == 400


def test_when_the_store_is_down_the_page_says_nothing_changed():
    class Down(MemoryDigestStore):
        def set_on(self, user_id, on):
            raise RestError(503, "PGRST000")

    env = real_settings_env(digest_store=Down())
    me = env.signed_in()
    r = me.post("/settings/weekly-email", {"weekly": "on"})
    assert r.status == 502 and "Nothing changed" in r.body and "PGRST000" not in r.body


def test_when_the_switch_cannot_be_read_the_settings_page_still_opens():
    class Down(MemoryDigestStore):
        def is_on(self, user_id):
            raise RestError(503, "PGRST000")

    me = real_settings_env(digest_store=Down()).signed_in()
    r = me.get("/settings")
    assert r.status == 200 and "can&#x27;t be read right now" in r.body or "can't be read right now" in r.body
    assert 'class="weeklyform"' not in r.body and "PGRST000" not in r.body


def test_delete_my_account_removes_the_switch_and_the_sent_weeks():
    store = MemoryDigestStore()
    store.set_on("alice", True)
    store.record("alice", WEEK, "sent", "2026-12-07")
    store.set_on("bob", True)
    env = real_settings_env(digest_store=store)
    me = env.signed_in()
    r = me.post("/settings/delete-account", {"confirm": "delete+my+account"})
    assert r.status == 303
    assert not store.is_on("alice") and store.due(WEEK) == ["bob"]
    assert store.is_on("bob")


@pytest.mark.parametrize("error", [RestError(404, "PGRST205"), RestError(500, "XX000"), RuntimeError("boom")])
def test_a_failing_digest_step_never_stops_the_account_from_being_deleted(error):
    class Broken(MemoryDigestStore):
        def delete_user(self, user_id):
            raise error

    env = real_settings_env(digest_store=Broken())
    me = env.signed_in()
    r = me.post("/settings/delete-account", {"confirm": "delete+my+account"})
    assert (r.status, r.location) == (303, "/account-deleted")
    assert env.auth.password(EMAIL, PASSWORD) is None  # the sign-in user is gone
    assert env.store_for("alice").read()["listings"] == []


def test_the_preview_site_has_the_switch_in_memory_and_no_mail(tmp_path):
    # no digest store given: the site keeps one in memory, so the switch works in the local preview
    env = real_settings_env()
    me = env.signed_in()
    assert me.post("/settings/weekly-email", {"weekly": "on"}).status == 303
    assert "is <strong>on</strong>" in weekly_block(me.get("/settings").body)


# --- the live settings ---

def test_live_settings_for_the_mail_key_and_the_cron_secret():
    from test_web_live import GOOD, problem_names
    from equanta.web.live import build_live_app
    for env in (GOOD, {**GOOD, "RESEND_API_KEY": KEY, "CRON_SECRET": SECRET}, {**GOOD, "RESEND_API_KEY": "", "CRON_SECRET": " "}):
        assert build_live_app(env, DEFAULT, "") is not None
    for name in ("RESEND_API_KEY", "CRON_SECRET"):
        err = problem_names({**GOOD, name: "bad value\nwith space"})
        assert err.names == [name] and "bad value" not in str(err)


def test_the_run_is_reachable_on_the_live_app_and_401s_without_the_secret():
    from test_web_live import GOOD, call
    from equanta.web.live import build_live_app
    app = build_live_app({**GOOD, "CRON_SECRET": SECRET}, DEFAULT, "")
    status, _, body = call(app, DIGEST_PATH)
    assert status.startswith("401") and "Not allowed" in body
    app = build_live_app(GOOD, DEFAULT, "")  # no secret set at all
    assert call(app, DIGEST_PATH)[0].startswith("401")
