"""Command line entry point.

equanta <csv>          screen a CSV (as in v0.1)
equanta add|import|list|remove|restore|status|gone|clear|report|open   work with your saved portfolio
"""

import argparse
import datetime
import re
import sys
from pathlib import Path

from .changes import blank_words, cleared_list, summary
from .config import Config, ConfigError, load_config
from .ingest import EmptyCSVError, IngestError, read_listings
from .memo import MEMO_MARKER, MEMO_NAME, memo_filename, render_memo
from .models import FIELDS, ScoreResult
from .portfolio import (
    FILE_NAME,
    DuplicateError,
    PortfolioError,
    add,
    clear_fields,
    is_private,
    load,
    locked,
    STATUSES,
    mark_gone,
    remove,
    restore,
    save,
    save_listing,
    set_status,
    to_listings,
)
from .page import render_page, write_page
from .report import DISCLAIMER, ranked_table, score_summary
from .scoring import score_all
from .verdict import verdict

# exit codes
OK, EMPTY, BAD_INPUT = 0, 1, 2

COMMANDS = ("add", "import", "list", "remove", "restore", "status", "gone", "clear", "report", "open")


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


# --- screen a CSV ----------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="equanta",
        description="Screen small-business listings into a ranked shortlist. "
        "Screening only, not financial advice. "
        f"Portfolio commands: {', '.join(COMMANDS)} (see equanta <command> -h).",
    )
    p.add_argument("csv", type=Path, help="listings CSV")
    p.add_argument("--config", type=Path, default=Path("config.toml"), help="settings file (default: config.toml)")
    p.add_argument("--out", type=Path, default=Path("output"), help="output folder (default: output/)")
    return p


def csv_main(argv: list[str]) -> int:
    args = build_parser().parse_args(argv)
    try:
        cfg = load_config(args.config)
    except ConfigError as e:
        return _fail(str(e))
    try:
        listings = read_listings(args.csv)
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
}


def portfolio_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--config", type=Path, default=Path("config.toml"), help="settings file (default: config.toml)")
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

    st = sub.add_parser("status", parents=[common], help="set your own status and note on a listing",
                        description="Your own tracking. It never changes the score or the rank.")
    st.add_argument("id")
    st.add_argument("status", nargs="?", default=None, help=f"one of: {', '.join(STATUSES)}")
    st.add_argument("--note", default=None, help='your note (replaces the old one; "" clears it)')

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
                       "bank loan bigger.")
    c.add_argument("id")
    c.add_argument("fields", nargs="+", metavar="FIELD", help=f"one or more of: {', '.join(FIELDS)}")

    sub.add_parser("report", parents=[common], help="write the ranked table and memos")
    return p


def _parse_quotes(items: list[str]) -> dict[str, str]:
    quotes = {}
    for item in items:
        field, sep, text = item.partition("=")
        if not sep or not field.strip() or not text.strip():
            raise PortfolioError(f'--quote needs FIELD=TEXT, got "{item}"')
        quotes[field.strip()] = text.strip()
    return quotes


def _scored(data: dict, cfg: Config) -> list[ScoreResult]:
    return score_all(to_listings(data), cfg)


def _change(args, cfg: Config, path: Path, today: str) -> int:
    """add, import or remove. Runs while holding the portfolio lock."""
    data = load(path)
    if args.command == "add":
        fields = {f: getattr(args, flag.replace("-", "_")) for flag, f in ADD_FLAGS.items()}
        fields = {f: v for f, v in fields.items() if v is not None}
        quotes = _parse_quotes(args.quote)
        entry, upd = save_listing(data, fields, source_url=args.source, quotes=quotes, today=today)
        save(path, data)
        result = next(r for r in _scored(data, cfg) if r.listing.row == entry["id"])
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
        entry = set_status(data, listing_id, args.status, args.note, today=today,
                           max_note=cfg.note_max_chars)
        save(path, data)
        name = plain(entry["fields"].get("name") or "(unnamed)")
        done = "" if args.note is None else ("; note saved" if entry.get("note") else "; note cleared")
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
        result = next(r for r in _scored(data, cfg) if r.listing.row == listing_id)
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


def portfolio_main(argv: list[str]) -> int:
    args = portfolio_parser().parse_args(argv)
    try:
        cfg = load_config(args.config)
    except ConfigError as e:
        return _fail(str(e))
    folder = (args.dir or Path(cfg.portfolio_dir)).expanduser()
    path = folder / FILE_NAME
    today = datetime.date.today().isoformat()

    try:
        if folder.exists() and not is_private(folder):
            print(f"equanta: warning: other users can open {folder}. "
                  f"Run: chmod 700 {folder}", file=sys.stderr)
        if args.command in ("add", "import", "remove", "restore", "status", "gone", "clear"):
            with locked(folder):  # load, change and save as one step
                return _change(args, cfg, path, today)
        if args.command == "open":
            from .app import serve  # only needed here

            return serve(folder, cfg)
        data = load(path)

        if args.command == "list" and args.removed:
            _print_removed(data)
            return OK

        if not data["listings"]:
            if args.command == "list":
                print(f"Portfolio is empty ({path}). Add one with: equanta add --name ...")
                return OK
            return _fail(f"portfolio is empty ({path}). Nothing written.", EMPTY)

        results = _scored(data, cfg)
        if args.command == "list":
            print(ranked_table(results, cfg, source=str(path), ids=[r.listing.row for r in results],
                               show_status=True))
            return OK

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

    except PortfolioError as e:
        return _fail(str(e))
    except OSError as e:
        return _fail(f"can't use the portfolio at {path}: {e}")


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv and argv[0] in COMMANDS:
        return portfolio_main(argv)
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
