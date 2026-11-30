"""Email to the early-access list, built against an interface only.

There is no real provider and no network call here. A `Mailer` is anything with
`send(message)`; `MemoryMailer` keeps what it was given, for tests.

The rule that matters most: no email can be built that its recipient cannot
unsubscribe from. `compose_early_access` refuses without a key, a secure site
address, a postal address and a contact. Every message carries a
List-Unsubscribe link and the one-click header (RFC 8058), and its footer has the
link, the postal address and why the person is getting it. Links hold only the
key and a tag made from it with the site secret (so the site can drop a forged
link without a store lookup), never the address, and nothing here logs an address.

A row with no unsubscribe key is skipped, never mailed. The live list starts empty at go-live,
so no row from before keys existed has to be backfilled.

TODO at public launch: confirm by email before anyone is mailed. A confirmed sign-up is the only thing
that may take a key off do_not_email.

Any future cancel, refund or renewal page must say access continues until the end of the paid term and show the end date.
"""

import re
import urllib.parse
from email.message import EmailMessage
from typing import NamedTuple, Protocol

from ..config import is_https_origin
from .early_access import DoNotEmail, EarlyAccess, is_unsub_key, unsubscribe_tag

REASON = "You're getting this because you asked for Equanta early access."
_LOCAL_HOSTS = ("127.0.0.1", "localhost")  # plain http is for tests against a local server only
_ADDRESS = re.compile(r"[^@\s<>\"',;]+@[^@\s<>\"',;]+")  # one plain address: nothing that could add a header or a recipient


class MailError(ValueError):
    """A message was refused. The text says why and never holds an address."""


class Mailer(Protocol):
    def send(self, message: EmailMessage) -> None:
        """Hand one message to a provider."""


class MemoryMailer:
    """Keeps every message it is given, in order. For tests."""

    def __init__(self) -> None:
        self.sent: list[EmailMessage] = []

    def send(self, message: EmailMessage) -> None:
        self.sent.append(message)


class SendCounts(NamedTuple):
    sent: int
    skipped: int  # rows with no unsubscribe key


def _origin_ok(origin, allow_insecure_for_tests: bool = False) -> bool:
    if is_https_origin(origin):
        return True
    if not allow_insecure_for_tests:  # production paths always need https
        return False
    if not isinstance(origin, str):
        return False
    try:
        parts = urllib.parse.urlsplit(origin)
        host, port = parts.hostname, parts.port
    except ValueError:
        return False
    return (parts.scheme == "http" and host in _LOCAL_HOSTS
            and origin == f"http://{host}" + (f":{port}" if port is not None else ""))


def _check_sender(origin, postal_address, contact, allow_insecure_for_tests: bool = False) -> None:
    # what every message needs, whoever it goes to
    if not _origin_ok(origin, allow_insecure_for_tests):
        raise MailError("The site origin must be https, like https://equanta.example (http only for localhost).")
    if not isinstance(postal_address, str) or not postal_address.strip():
        raise MailError("A postal address is required in every email (CAN-SPAM); site.postal_address is blank.")
    if not isinstance(contact, str) or not _ADDRESS.fullmatch(contact.strip()):
        raise MailError("A contact email address is required.")


def compose_early_access(email: str, key: str, subject: str, text: str, *,
                         origin: str, postal_address: str, contact: str, secret: bytes,
                         secret_min_bytes: int, allow_insecure_for_tests: bool = False) -> EmailMessage:
    """One message for one person, with both unsubscribe headers and the footer.
    allow_insecure_for_tests lets a localhost http origin through; nothing in the product sets it."""
    _check_sender(origin, postal_address, contact, allow_insecure_for_tests)
    if not is_unsub_key(key):
        raise MailError("An unsubscribe key is required: no email goes out without one.")
    if not isinstance(email, str) or not _ADDRESS.fullmatch(email):
        raise MailError("The recipient is not a plain email address.")
    # printable only: no line breaks (\n \r \x0b \x0c \x1c-\x1e \x85 U+2028 U+2029) and no control characters
    if not isinstance(subject, str) or not subject.isprintable():
        raise MailError("The subject must be one line of printable characters.")
    if not isinstance(secret, bytes) or len(secret) < secret_min_bytes:
        raise MailError(f"The site secret is required, at least {secret_min_bytes} bytes: "
                        "the unsubscribe link carries a tag made with it.")
    link = f"{origin}/unsubscribe/{key}/{unsubscribe_tag(secret, key)}"
    msg = EmailMessage()
    msg["To"] = email
    msg["From"] = contact.strip()
    msg["Subject"] = subject
    msg["List-Unsubscribe"] = f"<{link}>"
    msg["List-Unsubscribe-Post"] = "List-Unsubscribe=One-Click"
    msg.set_content(f"{text.rstrip()}\n\n--\nUnsubscribe: {link}\n{postal_address.strip()}\n{REASON}\n")
    return msg


def send_early_access(store: EarlyAccess, mailer: Mailer, subject: str, text: str, *,
                      origin: str, postal_address: str, contact: str, secret: bytes,
                      secret_min_bytes: int, do_not_email: DoNotEmail) -> SendCounts:
    """Send to every stored row that has a key; rows without one are skipped, never mailed.
    A row whose key is on do_not_email is skipped too (a second lock: an unsubscribe deletes the row,
    so this only matters if a row is somehow still there). Both kinds count as skipped. The list is
    required, so a send can never forget it; if it cannot be read the send stops.

    Nothing calls this yet: no email goes out until the owner supplies a postal address
    and a provider is wired in. It refuses up front (raising MailError, sending nothing)
    when the site origin, postal address or contact is not usable. A mailer error is not
    caught, so a half-finished send is never reported as done. Nothing here logs an address.
    """
    _check_sender(origin, postal_address, contact)
    sent = skipped = 0
    for email, key in store.recipients():
        if not key or do_not_email.has(key):
            skipped += 1
            continue
        mailer.send(compose_early_access(email, key, subject, text, origin=origin,
                                         postal_address=postal_address, contact=contact, secret=secret,
                                         secret_min_bytes=secret_min_bytes))
        sent += 1
    return SendCounts(sent, skipped)
