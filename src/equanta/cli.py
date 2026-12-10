"""Command line entry point.

equanta <csv>          screen a CSV (as in v0.1)
equanta add|import|list|remove|restore|status|gone|clear|report|export|open   work with your saved portfolio
equanta login|logout|upload   use the online portfolio from this Mac
equanta profile        the cash you can put into a deal (kept in your own portfolio only)
equanta uk-accounts    look up a UK company's filed accounts at Companies House
"""

import argparse
import datetime
import re
import secrets
import sys
import urllib.parse
from pathlib import Path

from .actions import ActionError, Actions
from .changes import blank_words, cleared_list, summary
from .config import Config, ConfigError, load_config
from .connection import (
    ConnectionError_,
    checked_site,
    delete_connection,
    load_connection,
    save_connection,
)
from .evidence import NUMBER_FIELDS, check_quotes
from .export import BOM, ranked_csv
from .ingest import EmptyCSVError, IngestError, read_listings
from .memo import MEMO_MARKER, MEMO_NAME, memo_filename, render_memo
from .models import FIELDS, ScoreResult
from .outside import is_filed_figure
from .portfolio import (
    FILE_NAME,
    DuplicateError,
    PortfolioError,
    add,
    clear_fields,
    clear_next_action,
    is_private,
    load,
    locked,
    STATUSES,
    mark_gone,
    plain_amount,
    remove,
    restore,
    save,
    save_listing,
    set_status,
    to_listings,
)
from .login import Listener, Services
from .page import render_page, write_page
from .remote import SIGN_IN_AGAIN, ApiClient, RemoteActions
from .report import DISCLAIMER, money, ranked_table, score_summary
from .scoring import score_all
from .store import FileStore
from .verdict import verdict

# exit codes
OK, EMPTY, BAD_INPUT = 0, 1, 2

COMMANDS = ("add", "import", "list", "remove", "restore", "status", "gone", "clear", "report", "export", "open",
            "login", "logout", "upload", "uk-accounts", "profile")

ONLINE_NOT_HERE = ("This Mac uses your online portfolio. Add listings with the Chrome extension "
                   "or Claude on your Mac (the Equanta connector), and see the report on the website.")
EXPORT_ONLINE = ("This Mac uses your online portfolio, and export reads the local file only. "
                 "Use Download CSV on your portfolio page on the website: {site}/portfolio")
NOT_CONNECTED = "This Mac is not connected to an online portfolio. Run `equanta login --site <address>` first."
# said after any login that did not finish: the Mac keeps whatever it had before
UNCHANGED = ("Your previous connection is unchanged. If the site issued a new Mac key, "
             "you can revoke it in Settings on the site.")
TIMED_OUT = ("Timed out waiting for approval. Run `equanta login` again; if the browser showed a warning "
             "about sending to this computer, allow it.")
BACK_ON_FILE = "This Mac is back on the local portfolio file."
KEY_STAYS_VALID = "The key stays valid until you revoke it in Settings on the site."
KEY_LEFT_BEHIND = ("The key could not be removed from the macOS Keychain. "
                   "Revoke it in Settings on the site, or delete the 'equanta' item in Keychain Access.")


def _is_our_memo(path: Path) -> bool:
    try:
        text = path.read_text(encoding="utf-8", errors="ignore")
        # the marker, or the disclaimer for memos written before the marker
        return text.startswith(MEMO_MARKER) or DISCLAIMER in text
    except OSError:
        return False


def write_outputs(results: list[ScoreResult], cfg: Config, out: Path, source: str) -> str:
    """Write ranked.md and one memo per listing. Returns the table."""
    names = [memo_filename(i, r) for i, r in enumerate(results, 1)]
    table = ranked_table(results, cfg, source=source, memo_names=names)
    out.mkdir(parents=True, exist_ok=True)
    # write the new files first, so a crash never leaves fewer memos
    (out / "ranked.md").write_text(table, encoding="utf-8")
    for i, (r, name) in enumerate(zip(results, names), 1):
        (out / name).write_text(render_memo(i, len(results), r, cfg), encoding="utf-8")
    # then remove memos from an earlier run so stale ones don't linger.
    # Only files we wrote: memo-style name and our disclaimer inside.
    current = set(names)
    for old in out.iterdir():
        if (old.name not in current and old.is_file()
                and MEMO_NAME.match(old.name) and _is_our_memo(old)):
            old.unlink()
    return table


def plain(text: str) -> str:
    # listing text printed to the terminal: no control characters
    return re.sub(r"[\x00-\x1f\x7f\x85\u2028\u2029]+", " ", text)


def _fail(msg: str, code: int = BAD_INPUT) -> int:
    print(f"equanta: {plain(msg)}", file=sys.stderr)
    return code


# --- settings file ---------------------------------------------------------

CONFIG_NAME = "config.toml"
# The config.toml that ships with Equanta: src/equanta/cli.py -> repo folder
SHIPPED_CONFIG = Path(__file__).resolve().parents[2] / CONFIG_NAME
CONFIG_HELP = "settings file (default: config.toml here, else the one that ships with Equanta)"


def _config_path(arg: Path | None) -> Path:
    """--config as given; else config.toml in this folder, else the shipped one."""
    if arg is not None:
        return arg
    here = Path(CONFIG_NAME)
    if here.is_file():
        return here
    if SHIPPED_CONFIG.is_file():
        return SHIPPED_CONFIG
    raise ConfigError(
        f"config file not found: looked for {here.resolve()} and {SHIPPED_CONFIG}. "
        "Pass --config with the path to your settings file")


# --- screen a CSV ----------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="equanta",
        description="Screen small-business listings into a ranked shortlist. "
        "Screening only, not financial advice. "
        f"Portfolio commands: {', '.join(COMMANDS)} (see equanta <command> -h).",
    )
    p.add_argument("csv", type=Path, help="listings CSV")
    p.add_argument("--config", type=Path, default=None, help=CONFIG_HELP)
    p.add_argument("--out", type=Path, default=Path("output"), help="output folder (default: output/)")
    return p


def csv_main(argv: list[str]) -> int:
    args = build_parser().parse_args(argv)
    try:
        cfg = load_config(_config_path(args.config))
    except ConfigError as e:
        return _fail(str(e))
    try:
        listings = read_listings(args.csv, cfg.sanity)
    except FileNotFoundError:
        return _fail(f"file not found: {args.csv}")
    except EmptyCSVError as e:
        return _fail(f"{e}. Nothing written.", EMPTY)
    except IngestError as e:
        return _fail(str(e))

    results = score_all(listings, cfg)
    table = write_outputs(results, cfg, args.out, source=str(args.csv))
    print(table)
    messy = sum(1 for r in results if r.has_data_issues)
    print(
        f"Wrote {args.out / 'ranked.md'} and {len(results)} memos to {args.out}/ "
        f"({len(results)} listings, {messy} with data issues)."
    )
    return OK


# --- portfolio -------------------------------------------------------------

# CLI flag -> CSV field
ADD_FLAGS = {
    "name": "name", "asking-price": "asking_price", "revenue": "revenue",
    "sde": "sde", "industry": "industry", "years": "years_in_business",
    "reason": "reason_for_sale", "seller-financing": "seller_financing_pct",
    "established-year": "established_year", "lease-years": "lease_years_remaining",
    "owner-hours": "owner_hours_per_week",
}


def portfolio_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--config", type=Path, default=None, help=CONFIG_HELP)
    common.add_argument("--dir", type=Path, help="portfolio folder (default: portfolio.dir in config)")

    p = argparse.ArgumentParser(prog="equanta", description="Your saved portfolio. Screening only, not financial advice.")
    sub = p.add_subparsers(dest="command", required=True)

    a = sub.add_parser("add", parents=[common], help="save one listing")
    for flag in ADD_FLAGS:
        a.add_argument(f"--{flag}", default=None)
    a.add_argument("--source", default="",
                   help="link to the listing. A link already saved is updated: "
                   "flags you leave out keep their saved value, and changes are recorded")
    a.add_argument("--quote", action="append", default=[], metavar="FIELD=TEXT",
                   help="the exact listing text a value came from (repeatable)")

    i = sub.add_parser("import", parents=[common], help="save every row of a CSV")
    i.add_argument("csv", type=Path)

    ls = sub.add_parser("list", parents=[common], help="show the ranked portfolio")
    ls.add_argument("--removed", action="store_true", help="show removed listings instead")

    r = sub.add_parser("remove", parents=[common], help="remove a listing by its ID (it's archived; undo with restore)")
    r.add_argument("id")

    rs = sub.add_parser("restore", parents=[common], help="put a removed listing back")
    rs.add_argument("id")

    sub.add_parser("open", parents=[common], help="open your portfolio in the browser, with Remove and Undo buttons")

    st = sub.add_parser("status", parents=[common], help="set your own stage, note and next step on a listing",
                        description="Your own tracking. It never changes the score or the rank.")
    st.add_argument("id")
    st.add_argument("status", nargs="?", default=None, help=f"one of: {', '.join(STATUSES)}")
    st.add_argument("--note", default=None, help='your note (replaces the old one; "" clears it)')
    st.add_argument("--next", dest="next_action", default=None, metavar="TEXT",
                    help='your next step, one line ("" clears it)')
    st.add_argument("--due", default=None, metavar="YYYY-MM-DD",
                    help='when the next step is due ("" clears it)')
    st.add_argument("--clear-next", action="store_true", help="clear the next step and its due date")

    g = sub.add_parser("gone", parents=[common], help="mark a listing as no longer listed",
                       description="Mark a saved listing as no longer for sale. It keeps its rank "
                       "and fades on the page. Adding its link again clears the mark.")
    g.add_argument("id")
    g.add_argument("--undo", action="store_true", help="clear the mark")

    c = sub.add_parser("clear", parents=[common], help="empty one or more fields on a saved listing",
                       description="Blank saved fields on purpose. Adding a link again with a field left "
                       "blank keeps the saved value, so use this to empty one. The old text stays in the "
                       "listing's history. A cleared field is flagged as missing, except seller_financing_pct: "
                       "blank there means no seller note (0%), so clearing it adds no flag and makes the "
                       "bank loan bigger. Clearing established_year, lease_years_remaining or owner_hours_per_week adds no flag either (they are optional).")
    c.add_argument("id")
    c.add_argument("fields", nargs="+", metavar="FIELD", help=f"one or more of: {', '.join(FIELDS)}")

    sub.add_parser("report", parents=[common], help="write the ranked table and memos")

    ex = sub.add_parser("export", parents=[common], help="write the ranked portfolio as a CSV for a spreadsheet",
                        description="One row per saved listing, in the same order as list. Removed listings "
                        "are left out. Like report, it reads the local portfolio file only: while this Mac "
                        "is connected to your online portfolio it is refused, and the website's "
                        "Download CSV link (on the portfolio page) gives the same file.")
    ex.add_argument("--out", metavar="FILE", default=None,
                    help="where to write it, or - to print it (default: equanta-portfolio-YYYY-MM-DD.csv "
                    "in the portfolio folder)")

    li = sub.add_parser("login", parents=[common], help="connect this Mac to your online portfolio",
                        description="Opens your browser to approve this Mac, then keeps the key in the "
                        "macOS Keychain. After this, list, status, gone, clear, remove, restore and open "
                        "use your online portfolio. Undo with: equanta logout")
    li.add_argument("--site", required=True, metavar="ADDRESS",
                    help="your Equanta site, like https://equanta.co")

    sub.add_parser("logout", parents=[common], help="take this Mac back to the local portfolio file",
                   description="Removes this Mac's key from the Keychain and the connection. "
                   "Your online portfolio is not changed.")

    pf = sub.add_parser("profile", parents=[common], help="show or set the cash you can put into a deal",
                        description="The cash you can put in, to see what it covers on each listing. It is kept "
                        "in your own portfolio only: never in a memo, a spreadsheet export or a shared page. "
                        "With no option, shows what is saved.")
    choice = pf.add_mutually_exclusive_group()
    choice.add_argument("--cash", default=None, metavar="N", help="the cash, in US dollars, like 150000")
    choice.add_argument("--clear", action="store_true", help="remove the saved cash")

    sub.add_parser("upload", parents=[common], help="move your local portfolio up to the online one, once",
                   description="Sends the local portfolio file to your online portfolio, which must be "
                   "empty. The local file is left as it is, as your backup.")
    return p


def _parse_quotes(items: list[str]) -> dict[str, str]:
    quotes = {}
    for item in items:
        field, sep, text = item.partition("=")
        if not sep or not field.strip() or not text.strip():
            raise PortfolioError(f'--quote needs FIELD=TEXT, got "{item}"')
        quotes[field.strip()] = text.strip()
    return quotes


def _check_cli_quotes(fields: dict[str, str], quotes: dict[str, str]) -> None:
    """Refuse a --quote that names an unknown field, has no value, or doesn't hold its number.
    Same check as the connector, but only for quoted numbers: a hand-typed number may go without a quote."""
    unknown = sorted(set(quotes) - set(FIELDS))
    if unknown:
        raise PortfolioError(f"--quote names an unknown field: {', '.join(unknown)}. Use: {', '.join(FIELDS)}")
    problems = [f"quote given for {f} but no {f} value" for f in quotes
                if f in NUMBER_FIELDS and not fields.get(f, "").strip()]
    if problems:
        raise PortfolioError("; ".join(problems))
    numbers = [f for f in NUMBER_FIELDS if f in quotes]
    problems = check_quotes({f: fields[f] for f in numbers}, {f: quotes[f] for f in numbers})
    if problems:
        raise PortfolioError("Not saved. " + " ".join(problems))


def _scored(data: dict, cfg: Config, today: str | None = None) -> list[ScoreResult]:
    return score_all(to_listings(data, cfg.sanity, today, cfg.outside), cfg)


def _change(args, cfg: Config, path: Path, today: str) -> int:
    """add, import or remove. Runs while holding the portfolio lock."""
    data = load(path, cfg)
    if args.command == "add":
        fields = {f: getattr(args, flag.replace("-", "_")) for flag, f in ADD_FLAGS.items()}
        fields = {f: v for f, v in fields.items() if v is not None}
        quotes = _parse_quotes(args.quote)
        _check_cli_quotes(fields, quotes)
        entry, upd = save_listing(data, fields, source_url=args.source, quotes=quotes, today=today)
        save(path, data)
        result = next(r for r in _scored(data, cfg, today) if r.listing.row == entry["id"])
        if upd:
            said = summary(upd.changes) if upd.changes else f"no changes since {upd.previous_check}"
            back = " It is back on the market." if upd.was_gone else ""
            print(f"{'Updated' if upd.changes else 'Checked'} #{entry['id']} {plain(result.listing.label)}: "
                  f"{plain(said)}.{back} {score_summary(result)}. Saved to {path}")
            return OK
        print(f"Added #{entry['id']} {plain(result.listing.label)}: {score_summary(result)}, "
              f"{len(result.red_flags)} red flags. Saved to {path}. Verdict: {verdict(result, cfg).label}.")
        return OK

    if args.command == "import":
        try:
            listings = read_listings(args.csv)
        except FileNotFoundError:
            return _fail(f"file not found: {args.csv}")
        except EmptyCSVError as e:
            return _fail(f"{e}. Nothing imported.", EMPTY)
        except IngestError as e:
            return _fail(str(e))
        added = skipped = 0
        for l in listings:
            try:
                add(data, l.raw, today=today)
                added += 1
            except DuplicateError:
                skipped += 1  # already saved
        if added:
            save(path, data)
        print(f"Imported {added} listings from {args.csv} ({skipped} already saved). "
              f"Portfolio: {len(data['listings'])} listings.")
        return OK

    if args.command in ("remove", "restore", "status", "gone", "clear"):
        try:
            listing_id = int(args.id.lstrip("#"))
        except ValueError:
            return _fail(f'listing ID must be a number like 3, got "{args.id}"')

    if args.command == "status":
        if args.clear_next and (args.next_action is not None or args.due is not None):
            return _fail("use --clear-next on its own, or --next and --due to set them")
        if args.clear_next and args.status is None and args.note is None:
            entry = clear_next_action(data, listing_id)
        else:
            entry = set_status(data, listing_id, args.status, args.note, today=today,
                               max_note=cfg.note_max_chars, next_action=args.next_action,
                               due=args.due, pipeline=cfg.pipeline)
            if args.clear_next:
                clear_next_action(data, listing_id)
        save(path, data)
        name = plain(entry["fields"].get("name") or "(unnamed)")
        done = "" if args.note is None else ("; note saved" if entry.get("note") else "; note cleared")
        if args.clear_next:
            done += "; next step cleared"
        elif args.next_action is not None:
            done += "; next step saved" if entry.get("next_action") else "; next step cleared"
        if args.due is not None:
            done += f"; due {entry['next_action_due']}" if entry.get("next_action_due") else "; due date cleared"
        print(f"#{listing_id} {name}: {STATUSES[entry['status']]}{done}.")
        return OK

    if args.command == "clear":
        done = clear_fields(data, listing_id, args.fields, today=today)
        who = f"#{listing_id} {plain(done.name or '(unnamed)')}"
        blank = blank_words(done.already_blank)
        if not done.changes:
            print(f"Nothing to clear: {blank} on {who}.")  # nothing written
            return OK
        save(path, data)
        result = next(r for r in _scored(data, cfg, today) if r.listing.row == listing_id)
        also = f" ({blank})" if blank else ""
        print(f"Cleared {plain(cleared_list(done.changes))} on {who}{also}. {score_summary(result)}, "
              f"{len(result.red_flags)} red flags. Saved to {path}. Verdict: {verdict(result, cfg).label}.")
        return OK

    if args.command == "gone":
        entry = mark_gone(data, listing_id, not args.undo, today)
        save(path, data)
        name = plain(entry["fields"].get("name") or "(unnamed)")
        if args.undo:
            print(f"#{listing_id} {name}: no longer marked as gone.")
        else:
            print(f"#{listing_id} {name}: no longer listed since {entry['gone']}.")
        return OK

    if args.command == "remove":
        entry = remove(data, listing_id, today)
        save(path, data)
        print(f"Removed #{listing_id} {plain(entry['fields'].get('name') or '(unnamed)')} "
              f"(undo with: equanta restore {listing_id}).")
        return OK

    if args.command == "restore":
        entry = restore(data, listing_id)
        save(path, data)
        print(f"Restored #{listing_id} {plain(entry['fields'].get('name') or '(unnamed)')}.")
        return OK
    raise AssertionError(args.command)


def _print_removed(data: dict) -> None:
    archived = data.get("archived", [])
    if not archived:
        print("No removed listings.")
        return
    for e in archived:
        name = plain(e["fields"].get("name") or "(unnamed)")
        print(f"#{e['id']} {name} (removed {plain(e.get('removed') or 'unknown date')}; "
              f"undo with: equanta restore {e['id']})")


# --- online mode -----------------------------------------------------------

def _terminal(text: str) -> str:
    # text from the site goes to the terminal: no control characters, but keep line breaks
    return re.sub(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\u2028\u2029]+", " ", str(text))


def _login(args, cfg: Config, folder: Path, services: Services) -> int:
    site = checked_site(args.site)
    state = secrets.token_urlsafe(32)
    listener = Listener(site, state)
    try:
        url = f"{site}/connect/mac?" + urllib.parse.urlencode({"port": listener.port, "state": state})
        print(f"Opening your browser to connect this Mac to {site}.")
        # after sign-in the site goes to Home, not back here, so the link may be needed again
        print(f"If the browser asks you to sign in first, sign in, then open this link again: {url}")
        print(f"Waiting up to {cfg.online.login_wait_seconds} seconds for you to approve (Ctrl+C to cancel).",
              flush=True)
        try:
            opened = services.open_browser(url)
        except Exception:  # a browser that can't open is not fatal; the link is printed
            opened = False
        if opened is False:
            print("The browser did not open. Open the link above yourself.", flush=True)
        try:
            key = listener.wait(cfg.online.login_wait_seconds, services.clock)
        except KeyboardInterrupt:
            return _fail("cancelled. " + UNCHANGED)
    finally:
        listener.close()
    if key is None:
        return _fail(f"{TIMED_OUT} {UNCHANGED}")

    # Check the key against the site while it is only in memory. A key that
    # fails never touches the Keychain or the connection file.
    try:
        ApiClient(site, key, cfg.online.client_timeout_seconds, services.opener).get("/api/listings")
    except ActionError as e:
        return _fail(f"{e} {UNCHANGED}")
    except KeyboardInterrupt:
        return _fail("cancelled. " + UNCHANGED)
    # It works: now store it. If that fails, put back what was there before.
    old_site = _old_site(folder)
    old_key = _old_key(services, site, folder)
    try:
        services.keychain.put(site, folder, key)
        save_connection(folder, site)
    except (PortfolioError, OSError, KeyboardInterrupt) as e:
        if isinstance(e, KeyboardInterrupt):
            problems = ["cancelled."]
        elif isinstance(e, OSError):
            problems = [f"can't save the connection ({e.strerror})."]
        else:
            problems = [str(e)]
        try:
            if old_key is UNKNOWN:
                # the old entry could not be read, so it is not ours to delete or overwrite
                problems.append("The Keychain entry could not be checked before saving, so it was left as it is.")
            elif old_key:
                services.keychain.put(site, folder, old_key)
            else:
                services.keychain.delete(site, folder)
        except ConnectionError_ as k:
            problems.append(str(k))
        return _fail(" ".join(problems) + " " + UNCHANGED)
    if old_site and old_site != site:
        # this folder used to point at another site: its key is no longer needed
        try:
            services.keychain.delete(old_site, folder)
        except ConnectionError_:
            print(f"equanta: the key for {old_site} could not be removed from the Keychain. "
                  "Revoke it in Settings on that site.", file=sys.stderr)
    print(f"Connected to {site}. This Mac now uses your online portfolio.")
    return OK


UNKNOWN = object()  # "could not read the old key", as opposed to None ("there was none")


def _old_site(folder: Path) -> str | None:
    # the site this folder was connected to, if the file can be read
    try:
        return load_connection(folder)
    except ConnectionError_:
        return None


def _old_key(services: Services, site: str, folder: Path):
    # the key stored before this login: a string, None if none, or UNKNOWN if it can't be read
    try:
        return services.keychain.get(site, folder)
    except ConnectionError_:
        return UNKNOWN


def _logout(folder: Path, services: Services) -> int:
    # Works even when connection.json is damaged. Then the site is unknown, so
    # the Keychain entry can't be named and is left alone.
    site, readable = None, True
    try:
        site = load_connection(folder)
    except ConnectionError_:
        readable = False
    stuck = False
    if site is not None:
        try:
            services.keychain.delete(site, folder)
        except ConnectionError_:
            stuck = True
    had = delete_connection(folder)
    if site is None and readable and not had:
        print("This Mac was not connected. It uses the local portfolio file.")
        return OK
    print(BACK_ON_FILE)
    print(KEY_STAYS_VALID)
    if not readable:
        print("equanta: the connection file could not be read, so this Mac's key may still be in "
              "the Keychain. Revoke it in Settings on the site.", file=sys.stderr)
    if stuck:
        print(f"equanta: {KEY_LEFT_BEHIND}", file=sys.stderr)
        return BAD_INPUT
    return OK


def _leave_out_filed(data: dict, cfg: Config) -> int:
    """Take the UK filed-accounts figures out of the copy that goes online and return how many. The site
    cannot tell them from typed figures, so it refuses them; leaving them out keeps the rest uploadable."""
    left = 0
    for entry in data["listings"] + data.get("archived", []):
        figures = entry.get("outside")
        if isinstance(figures, list):
            kept = [f for f in figures if not is_filed_figure(f, cfg)]
            left += len(figures) - len(kept)
            if kept:
                entry["outside"] = kept
            else:
                entry.pop("outside", None)
    return left


def _upload(client: ApiClient, path: Path, cfg: Config) -> int:
    data = load(path, cfg)
    if not data["listings"] and not data.get("archived"):
        return _fail(f"the local portfolio is empty ({path}). Nothing to upload.", EMPTY)
    left = _leave_out_filed(data, cfg)  # the local file is untouched; only this copy changes
    reply = client.post("/api/import", {"portfolio": data})
    message = reply.get("message")
    print(_terminal(message) if isinstance(message, str) else "Uploaded.")
    if left:
        print(f"{left} UK filed-accounts figure{'s' if left != 1 else ''} stay{'' if left != 1 else 's'} on this "
              "Mac; online copies don't take filed figures yet.")
    print(f"Your local file is unchanged ({path}); keep it as a backup.")
    return OK


def _online_main(args, cfg: Config, folder: Path, site: str, services: Services) -> int:
    """Commands while this Mac is connected. Nothing here touches portfolio.json."""
    if args.command in ("add", "import", "report"):
        return _fail(ONLINE_NOT_HERE)
    if args.command == "export":
        return _fail(EXPORT_ONLINE.format(site=site))
    if args.command == "open":
        url = f"{site}/portfolio"
        print(f"Opening {url}")
        services.open_browser(url)
        return OK
    if args.command == "list" and args.removed:
        return _fail(f"removed listings are on the website: {site}/portfolio")
    if args.command in ("remove", "restore", "status", "gone", "clear"):
        try:
            listing_id = int(args.id.lstrip("#"))
        except ValueError:
            return _fail(f'listing ID must be a number like 3, got "{args.id}"')

    key = services.keychain.get(site, folder)
    if not key:
        return _fail(SIGN_IN_AGAIN)  # never falls back to the local file
    client = ApiClient(site, key, cfg.online.client_timeout_seconds, services.opener)
    if args.command == "upload":
        return _upload(client, folder / FILE_NAME, cfg)
    remote = RemoteActions(client, cfg, folder)
    if args.command == "profile":
        return _profile(args, remote)

    if args.command == "list":
        results = remote.results()
        if not results:
            print(f"Your online portfolio is empty ({site}). Add listings with the Chrome extension or Claude on your Mac (the Equanta connector).")
            return OK
        print(ranked_table(results, cfg, source=remote.label, ids=[r.listing.row for r in results],
                           show_status=True))
        return OK
    if args.command == "status":
        done = remote.set_status(listing_id, args.status or "", args.note, args.next_action, args.due,
                                 args.clear_next)
    elif args.command == "gone":
        done = remote.mark_gone(listing_id, not args.undo)
    elif args.command == "clear":
        done = remote.clear_fields(listing_id, args.fields)
    elif args.command == "remove":
        done = remote.remove(listing_id)
    elif args.command == "restore":
        done = remote.restore(listing_id)
    else:
        raise AssertionError(args.command)
    print(_terminal(done))
    return OK


def _profile(args, actions) -> int:
    """equanta profile: show, set (--cash) or remove (--clear) the buyer's cash. Same for file and online."""
    if args.clear:
        print(_terminal(actions.set_buyer_cash(None)))
    elif args.cash is not None:
        amount = plain_amount(args.cash)
        if amount is None:
            return _fail("cash must be a plain number above 0, like 150000 or 150,000 (no $ or letters)")
        print(_terminal(actions.set_buyer_cash(amount)))
    else:
        cash = actions.buyer_cash()
        print("No cash set." if cash is None else f"Cash you can put in: {money(cash)}.")
    return OK


def _export(args, cfg: Config, results: list[ScoreResult], folder: Path, today: str) -> int:
    text = ranked_csv(results, cfg)
    if args.out == "-":
        sys.stdout.write(text)
        return OK
    target = args.out or folder / f"equanta-portfolio-{today}.csv"
    if Path(target).resolve() == (folder / FILE_NAME).resolve():  # never overwrite the saved listings
        return _fail(f"{target} is the portfolio file itself. Choose another file for --out. Nothing written.")
    try:
        Path(target).write_text(BOM + text, encoding="utf-8")
    except OSError as e:
        return _fail(f"can't write {target}: {e.strerror}")
    print(f"Wrote {len(results)} listings to {target}")
    return OK


def portfolio_main(argv: list[str], services: Services | None = None) -> int:
    args = portfolio_parser().parse_args(argv)
    services = services or Services()
    try:
        cfg = load_config(_config_path(args.config))
    except ConfigError as e:
        return _fail(str(e))
    folder = (args.dir or Path(cfg.portfolio_dir)).expanduser()
    path = folder / FILE_NAME
    today = datetime.date.today().isoformat()

    try:
        if folder.exists() and not is_private(folder):
            print(f"equanta: warning: other users can open {folder}. "
                  f"Run: chmod 700 {folder}", file=sys.stderr)
        if args.command == "login":
            return _login(args, cfg, folder, services)
        if args.command == "logout":
            return _logout(folder, services)
        site = load_connection(folder)  # None = file mode; a damaged file is refused, not ignored
        if site is not None:
            return _online_main(args, cfg, folder, site, services)
        if args.command == "upload":
            return _fail(NOT_CONNECTED)
        if args.command in ("add", "import", "remove", "restore", "status", "gone", "clear"):
            with locked(folder):  # load, change and save as one step
                return _change(args, cfg, path, today)
        if args.command == "profile":  # works with no listings saved
            return _profile(args, Actions(FileStore(folder, cfg), cfg))
        if args.command == "open":
            from .app import serve  # only needed here

            return serve(folder, cfg)
        data = load(path, cfg)

        if args.command == "list" and args.removed:
            _print_removed(data)
            return OK

        if not data["listings"]:
            if args.command == "list":
                print(f"Portfolio is empty ({path}). Add one with: equanta add --name ...")
                return OK
            return _fail(f"portfolio is empty ({path}). Nothing written.", EMPTY)

        results = _scored(data, cfg, today)
        if args.command == "list":
            print(ranked_table(results, cfg, source=str(path), ids=[r.listing.row for r in results],
                               show_status=True))
            return OK

        if args.command == "export":
            return _export(args, cfg, results, folder, today)

        # report
        out = folder / "output"
        write_outputs(results, cfg, out, source=str(path))
        names = [memo_filename(i, r) for i, r in enumerate(results, 1)]
        page = out / "portfolio.html"
        write_page(page, render_page(results, cfg, memo_names=names,
                                     ids=[r.listing.row for r in results], today=today))
        print(f"Wrote {out / 'ranked.md'} and {len(results)} memos to {out}/")
        print(f"Open your portfolio: {page.resolve().as_uri()}")
        return OK

    except (PortfolioError, ActionError) as e:  # ConnectionError_ is a PortfolioError
        return _fail(str(e))
    except OSError as e:
        return _fail(f"can't use the portfolio at {path}: {e}")


def main(argv: list[str] | None = None, services: Services | None = None, house=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv and argv[0] == "uk-accounts":
        from .companies_house import cli as uk_accounts  # only needed here

        return uk_accounts(argv[1:], house)
    if argv and argv[0] in COMMANDS:
        return portfolio_main(argv, services)
    return csv_main(argv)


def connector_main() -> int:
    # the connector needs the optional mcp package
    try:
        from .connector import main as run
    except ModuleNotFoundError as e:
        if (e.name or "").split(".")[0] in ("mcp", "mcp_types"):
            return _fail("the connector needs the mcp extra. Install it with: uv sync --extra mcp")
        raise
    return run()


if __name__ == "__main__":
    sys.exit(main())
