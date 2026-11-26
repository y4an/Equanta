"""Command line entry point: screenr <csv>."""

import argparse
import sys
from pathlib import Path

from .config import ConfigError, load_config
from .ingest import EmptyCSVError, IngestError, read_listings
from .memo import MEMO_NAME, memo_filename, render_memo
from .report import DISCLAIMER, ranked_table
from .scoring import score_all

# exit codes
OK, EMPTY, BAD_INPUT = 0, 1, 2


def _is_our_memo(path: Path) -> bool:
    try:
        return DISCLAIMER in path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return False


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="screenr",
        description="Screen small-business listings into a ranked shortlist. "
        "Screening only, not financial advice.",
    )
    p.add_argument("csv", type=Path, help="listings CSV")
    p.add_argument("--config", type=Path, default=Path("config.toml"), help="settings file (default: config.toml)")
    p.add_argument("--out", type=Path, default=Path("output"), help="output folder (default: output/)")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    try:
        cfg = load_config(args.config)
    except ConfigError as e:
        print(f"screenr: {e}", file=sys.stderr)
        return BAD_INPUT

    try:
        listings = read_listings(args.csv)
    except FileNotFoundError:
        print(f"screenr: file not found: {args.csv}", file=sys.stderr)
        return BAD_INPUT
    except EmptyCSVError as e:
        print(f"screenr: {e}. Nothing written.", file=sys.stderr)
        return EMPTY
    except IngestError as e:
        print(f"screenr: {e}", file=sys.stderr)
        return BAD_INPUT

    results = score_all(listings, cfg)
    names = [memo_filename(i, r) for i, r in enumerate(results, 1)]
    table = ranked_table(results, cfg, source=str(args.csv), memo_names=names)

    args.out.mkdir(parents=True, exist_ok=True)
    # remove memos from an earlier run so stale ones don't linger.
    # Only files we wrote: memo-style name and our disclaimer inside.
    for old in args.out.iterdir():
        if old.is_file() and MEMO_NAME.match(old.name) and _is_our_memo(old):
            old.unlink()

    out_file = args.out / "ranked.md"
    out_file.write_text(table, encoding="utf-8")
    for i, (r, name) in enumerate(zip(results, names), 1):
        (args.out / name).write_text(render_memo(i, len(results), r, cfg), encoding="utf-8")

    print(table)
    messy = sum(1 for r in results if r.has_data_issues)
    print(
        f"Wrote {out_file} and {len(results)} memos to {args.out}/ "
        f"({len(results)} listings, {messy} with data issues)."
    )
    return OK


if __name__ == "__main__":
    sys.exit(main())
