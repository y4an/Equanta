"""Early-access email: built against an interface only (no provider, no network).

The rule: no email can be built that its recipient cannot unsubscribe from.
"""

import logging

import pytest

import equanta.web.mail as mail
from conftest import DEFAULT
from equanta.web.early_access import MemoryEarlyAccess, unsubscribe_key
from equanta.web.mail import MailError, MemoryMailer, compose_early_access, send_early_access

EMAIL = "a@example.com"
KEY = unsubscribe_key(b"s" * 32, EMAIL)
ORIGIN = "https://equanta.example"
POSTAL = "1 Example Street, Springfield 00000"
CONTACT = "hello@equanta.example"
REASON = "You're getting this because you asked for Equanta early access."


def compose(**over):
    args = dict(email=EMAIL, key=KEY, subject="Equanta is open", text="Hello.\n",
                origin=ORIGIN, postal_address=POSTAL, contact=CONTACT)
    args.update(over)
    return compose_early_access(args.pop("email"), args.pop("key"), args.pop("subject"), args.pop("text"), **args)


def body(msg):
    return msg.get_content()


# --- what a built message holds ---

def test_message_has_both_unsubscribe_headers():
    msg = compose()
    assert msg["List-Unsubscribe"] == f"<{ORIGIN}/unsubscribe/{KEY}>"
    assert msg["List-Unsubscribe-Post"] == "List-Unsubscribe=One-Click"  # RFC 8058


def test_message_addresses_and_subject():
    msg = compose()
    assert (msg["To"], msg["From"], msg["Subject"]) == (EMAIL, CONTACT, "Equanta is open")


def test_body_ends_with_the_link_the_postal_address_and_why():
    lines = body(compose(text="Hello.")).rstrip("\n").split("\n")
    assert lines[-3:] == [f"Unsubscribe: {ORIGIN}/unsubscribe/{KEY}", POSTAL, REASON]
    assert lines[0] == "Hello."


def test_the_footer_survives_a_long_or_footer_like_body():
    msg = compose(text="Unsubscribe: nowhere\n" * 50)
    assert body(msg).rstrip("\n").endswith(REASON)


def test_the_link_never_holds_the_address():
    msg = compose()
    assert EMAIL not in msg["List-Unsubscribe"] and "example.com" not in msg["List-Unsubscribe"]


def test_a_local_http_origin_is_allowed_for_tests():
    for origin in ("http://127.0.0.1:8765", "http://localhost", "http://localhost:3000"):
        assert compose(origin=origin)["List-Unsubscribe"] == f"<{origin}/unsubscribe/{KEY}>"


# --- what it refuses ---

@pytest.mark.parametrize("key", ["", None, "abc", KEY[:-1], KEY.upper(), KEY + "0"])
def test_refuses_a_missing_or_odd_key(key):
    with pytest.raises(MailError, match="unsubscribe key"):
        compose(key=key)


@pytest.mark.parametrize("origin", [
    "", "http://equanta.example", "http://192.0.2.1", "ftp://equanta.example", "equanta.example",
    "https://equanta.example/", "https://equanta.example/path", "https://user@equanta.example",
    "https://equanta.example?x=1", "http://localhost.evil.example", "http://127.0.0.1/path", "javascript:alert(1)"])
def test_refuses_an_origin_that_is_not_https(origin):
    with pytest.raises(MailError, match="origin"):
        compose(origin=origin)


@pytest.mark.parametrize("postal", ["", "   ", "\n\t", None])
def test_refuses_a_blank_postal_address(postal):
    with pytest.raises(MailError, match="postal address"):
        compose(postal_address=postal)


@pytest.mark.parametrize("contact", ["", "  ", None])
def test_refuses_a_blank_contact(contact):
    with pytest.raises(MailError, match="contact"):
        compose(contact=contact)


@pytest.mark.parametrize("field,value", [("email", "a@example.com\nBcc: x@example.com"), ("email", ""),
                                         ("email", "no-at-sign"), ("subject", "Hi\r\nBcc: x@example.com"),
                                         ("contact", "a@example.com\nBcc: x@example.com")])
def test_refuses_header_injection_and_odd_recipients(field, value):
    with pytest.raises(MailError):
        compose(**{field: value})


def test_the_shipped_postal_address_is_blank_so_nothing_can_be_sent_yet():
    assert DEFAULT.site.postal_address == ""
    with pytest.raises(MailError, match="postal address"):
        compose(postal_address=DEFAULT.site.postal_address)


# --- sending ---

def stored(*rows):
    store = MemoryEarlyAccess(100)
    for email, key in rows:
        store.add(email, "t", key)
    return store


def send(store, mailer, **over):
    args = dict(subject="Equanta is open", text="Hello.\n", origin=ORIGIN, postal_address=POSTAL, contact=CONTACT)
    args.update(over)
    return send_early_access(store, mailer, **args)


def test_send_goes_to_every_keyed_row_and_skips_keyless_ones():
    other = unsubscribe_key(b"s" * 32, "b@example.com")
    store = stored((EMAIL, KEY), ("old@example.com", ""), ("b@example.com", other))
    mailer = MemoryMailer()
    counts = send(store, mailer)
    assert (counts.sent, counts.skipped) == (2, 1) and tuple(counts) == (2, 1)
    assert [m["To"] for m in mailer.sent] == [EMAIL, "b@example.com"]
    assert [m["List-Unsubscribe"] for m in mailer.sent] == [
        f"<{ORIGIN}/unsubscribe/{KEY}>", f"<{ORIGIN}/unsubscribe/{other}>"]  # each one its own link


def test_every_sent_message_can_be_unsubscribed_from():
    store = stored((EMAIL, KEY))
    mailer = MemoryMailer()
    send(store, mailer)
    (msg,) = mailer.sent
    assert msg["List-Unsubscribe"] and msg["List-Unsubscribe-Post"]
    assert f"{ORIGIN}/unsubscribe/{KEY}" in body(msg)


def test_send_refuses_everything_while_the_postal_address_is_blank():
    store = stored((EMAIL, KEY))
    mailer = MemoryMailer()
    with pytest.raises(MailError, match="postal address"):
        send(store, mailer, postal_address="")
    assert mailer.sent == []


def test_send_refuses_even_when_no_row_is_sendable():
    mailer = MemoryMailer()
    with pytest.raises(MailError):
        send(stored(), mailer, postal_address="")
    assert mailer.sent == []


def test_send_to_an_empty_list_sends_nothing():
    counts = send(stored(), MemoryMailer())
    assert tuple(counts) == (0, 0)


def test_a_mailer_failure_is_not_hidden():
    class Down:
        def send(self, message):
            raise RuntimeError("provider down")

    with pytest.raises(RuntimeError):
        send(stored((EMAIL, KEY)), Down())


def test_no_log_line_holds_an_address(caplog, capsys):
    caplog.set_level(logging.DEBUG)
    store = stored((EMAIL, KEY), ("old@example.com", ""))
    send(store, MemoryMailer())
    seen = capsys.readouterr()
    for text in (caplog.text, seen.out, seen.err):
        assert "example.com" not in text


def test_memory_mailer_is_a_mailer():
    assert isinstance(MemoryMailer().sent, list)
    assert callable(MemoryMailer().send)


def test_the_module_notes_what_a_future_cancel_page_must_say():
    assert ("Any future cancel, refund or renewal page must say access continues until the end of the "
            "paid term and show the end date.") in " ".join(mail.__doc__.split())
