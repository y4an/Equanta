"""What Equanta does with a portfolio, in one place.

The connector and the web API both call these methods, so they give the same
replies and the same refusals. Every refusal is an ActionError with a plain
message. The store decides where the data lives (a file, or online).
"""

import contextlib
import datetime
from collections.abc import Callable, Iterator
from dataclasses import dataclass

from .changes import blank_words, cleared_list, short, summary
from .afford import lender_view
from .config import Config
from .criteria import KEYS as CRITERIA_KEYS, WORDS as CRITERIA_WORDS, Criteria, criteria_to_dict
from .evidence import check_quotes
from .memo import render_memo
from .models import FIELDS
from .portfolio import (
    STATUSES, PortfolioError, QueueFull, clear_addbacks, clear_fields, clear_next_action, get_cash, get_criteria, mark_gone,
    queue_add, queue_item, queue_remove, queue_summaries, remove, restore, save_listing,
    set_addbacks, set_cash, set_criteria, set_status, to_listings,
)
from .dossier import ANSWERS, one_line_summary, set_dossier
from .outside import label as outside_label, set_outside
from .ratings import set_ratings
from .report import DISCLAIMER, money, ranked_table, score_summary
from .research import run_summary, set_research
from .scoring import ScoreResult, score_all
from .store import ConflictError, Store
from .verdict import verdict

CHANGED = "The listing changed while saving. Check show_portfolio to see where it stands."
NOT_EMPTY = "The online portfolio already has listings. Upload only works into an empty one."
NOT_EMPTY_QUEUE = "The online queue already has waiting pages. Upload only works into an empty one."
MAYBE_SAVED = " It may not have been saved; check the portfolio before trying again."


class ActionError(Exception):
    """A refusal or a failure, with a message fit to show the user."""

    def __init__(self, message: str, conflict: bool = False, unavailable: bool = False):
        super().__init__(message)
        self.conflict = conflict  # True when someone else saved in between
        self.unavailable = unavailable  # True when the online store could not be reached


@dataclass(frozen=True)
class Saved:
    listing_id: int
    text: str


@dataclass(frozen=True)
class Queued:
    """What saving a page to the queue did. The message never holds the page's title or text."""

    message: str
    count: int  # pages waiting now
    replaced: bool  # the link was already waiting; its saved copy was updated
    truncated: bool  # the text was cut at queue.text_max_chars
    already_saved: bool  # the link is also a saved listing


def _today() -> str:
    return datetime.date.today().isoformat()


def _verdict_line(r, cfg) -> str:
    v = verdict(r, cfg)
    return f"Verdict: {v.label} ({v.meaning})."


class Actions:
    def __init__(self, store: Store, cfg: Config, today: Callable[[], str] = _today):
        self.store = store
        self.cfg = cfg
        self.today = today

    @contextlib.contextmanager
    def _changing(self, prefix: str = "") -> Iterator[dict]:
        """Open a change. Store errors become ActionError, with the prefix in front."""
        try:
            with self.store.change() as data:
                yield data
        except ConflictError as e:
            raise ActionError(f"{prefix}{e}", conflict=True) from None
        except PortfolioError as e:
            if getattr(e, "unavailable", False):
                # the call may have gone through, so never say "Not saved"
                raise ActionError(f"{e}.{MAYBE_SAVED}", unavailable=True) from None
            raise ActionError(f"{prefix}{e}") from None
        except OSError as e:
            raise ActionError(f"{prefix}can't write the portfolio ({e.strerror})") from None

    def results(self) -> list[ScoreResult]:
        """Every saved listing, scored and ranked."""
        try:
            data = self.store.read()
        except PortfolioError as e:
            raise ActionError(str(e), unavailable=getattr(e, "unavailable", False)) from None
        except OSError as e:
            raise ActionError(f"can't read the portfolio: {e.strerror}") from None
        return score_all(to_listings(data, self.cfg.sanity, self.today(), self.cfg.outside), self.cfg)

    def _find(self, listing_id: int):
        """The listing's rank and result, or ActionError if it was removed meanwhile."""
        try:
            results = self.results()
        except ActionError as e:
            if e.unavailable:  # we only get here after a save
                raise ActionError(f"{e}.{MAYBE_SAVED}", unavailable=True) from None
            raise
        found = next(((i, r) for i, r in enumerate(results, 1) if r.listing.row == listing_id), None)
        if found is None:  # another run removed it after our change was saved
            raise ActionError(CHANGED)
        return found[0], found[1], len(results)

    def _screen_lines(self, rank: int, r, total: int) -> list[str]:
        flags = r.shown_flags
        return [
            f"{score_summary(r)}, rank {rank} of {total}.",
            _verdict_line(r, self.cfg),
            "Red flags to verify:" if flags else "No red flags found by screening (that does not mean there are none).",
            *[f"- {short(f, 200)}" for f in flags],
            DISCLAIMER,
        ]

    def add_listing(self, fields: dict[str, str], quotes: dict[str, str], source_url: str = "") -> Saved:
        unknown_fields = sorted(set(fields) - set(FIELDS))
        if unknown_fields:
            raise ActionError(f"fields has unknown fields: {short(', '.join(unknown_fields), 200)}. Use: {', '.join(FIELDS)}")
        fields = {k: v.strip() for k, v in fields.items() if v and v.strip()}
        quotes = {k: v.strip() for k, v in (quotes or {}).items() if v and v.strip()}
        unknown = sorted(set(quotes) - set(FIELDS))
        if unknown:
            raise ActionError(f"quotes has unknown fields: {short(', '.join(unknown), 200)}. Use: {', '.join(FIELDS)}")
        problems = check_quotes(fields, quotes)
        if problems:
            raise ActionError("Not saved. " + " ".join(problems))
        with self._changing("Not saved: ") as data:
            entry, upd = save_listing(data, fields, source_url=source_url, quotes=quotes,
                                      today=self.today())
        rank, r, total = self._find(entry["id"])
        if upd:
            back = " It is listed again (it was marked no longer listed)." if upd.was_gone else ""
            if upd.changes:
                head = f"Updated #{entry['id']} {short(r.listing.label)}: {short(summary(upd.changes, entry.get("history"), entry["fields"]["asking_price"]), 300)}.{back}"
            else:
                head = f"No changes since {upd.previous_check} (#{entry['id']} {short(r.listing.label)}).{back}"
        else:
            head = f"Saved as portfolio ID {entry['id']}: {short(r.listing.label)}."
        return Saved(entry["id"], "\n".join([head, *self._screen_lines(rank, r, total)]))

    def import_portfolio(self, doc: dict) -> None:
        """Put a whole checked portfolio into an empty store, once. The check is
        inside the change, so nothing saved in between is overwritten. The
        store's next ID is never lowered, so an ID used before is not reused."""
        with self._changing("Not uploaded: ") as data:
            if data.get("listings") or data.get("archived"):
                raise ActionError(NOT_EMPTY, conflict=True)
            # waiting pages are not listings, so a store holding only a queue still counts as empty; its
            # pages and queue next_id are kept. Pages on both sides: refused, nothing is merged.
            held, sent = data.get("queue"), doc.get("queue")
            if held and held["items"] and sent and sent["items"]:
                raise ActionError(NOT_EMPTY_QUEUE, conflict=True)
            new = {**doc, "next_id": max(doc["next_id"], data.get("next_id", 1))}
            queues = [q for q in (held, sent) if q]
            data.clear()
            data.update(new)
            if queues:
                pages = (held["items"] if held and held["items"] else sent["items"] if sent else [])
                data["queue"] = {"next_id": max(q["next_id"] for q in queues), "items": pages}

    def show_portfolio(self) -> str:
        results = self.results()
        if not results:
            return "The portfolio is empty. Add a listing with add_listing."
        return ranked_table(results, self.cfg, source=self.store.label,
                            ids=[r.listing.row for r in results], show_status=True)

    def get_memo(self, listing_id: int) -> str:
        results = self.results()
        for rank, r in enumerate(results, 1):
            if r.listing.row == listing_id:
                return render_memo(rank, len(results), r, self.cfg)
        raise ActionError(f"No listing with ID {listing_id}. Use show_portfolio to see the IDs.")

    def set_status(self, listing_id: int, status: str = "", note: str | None = None,
                   next_action: str | None = None, next_action_due: str | None = None,
                   clear_next: bool = False) -> str:
        """None keeps a part; "" empties a note, next action or due date; clear_next empties both of the last two."""
        if clear_next and (next_action is not None or next_action_due is not None):
            raise ActionError("Not changed: clear the next action, or set one, not both")
        with self._changing("Not changed: ") as data:
            before = next((x.get("status", "new") for x in data["listings"] if x["id"] == listing_id), "")
            stage = status.strip() or None
            if clear_next and stage is None and note is None:
                entry = clear_next_action(data, listing_id)
            else:
                entry = set_status(data, listing_id, stage, note, today=self.today(),
                                   max_note=self.cfg.note_max_chars, next_action=next_action,
                                   due=next_action_due, pipeline=self.cfg.pipeline)
                if clear_next:
                    clear_next_action(data, listing_id)
        name = short(entry["fields"].get("name") or "(unnamed)")
        note_text = f' Note: "{short(entry["note"], 200)}".' if entry.get("note") else " No note."
        if entry.get("next_action"):
            due = f" (due {entry['next_action_due']})" if entry.get("next_action_due") else ""
            note_text += f' Next: "{short(entry["next_action"], 200)}"{due}.'
        elif entry.get("next_action_due"):
            note_text += f" Next step due {entry['next_action_due']}."
        was = f" (was {STATUSES.get(before, before)})" if before and before != entry["status"] else ""
        tip = (f" A deep dive is available: ask Claude to research ID {listing_id}."
               if entry["status"] == "nda" else "")
        return f"ID {listing_id} {name}: {STATUSES[entry['status']]}{was}.{note_text}{tip}"

    def save_research(self, listing_id: int, depth: str, findings: list[dict],
                      researchers: int = 1, brand: str = "") -> str:
        with self._changing("Not saved: ") as data:
            run = set_research(data, listing_id, depth, findings, researchers,
                               self.today(), limits=self.cfg.research, brand=brand)
        n, srcs = run_summary(run)
        return (f"Saved {n} finding{'' if n == 1 else 's'} from {srcs} source{'' if srcs == 1 else 's'} "
                f"for ID {listing_id} ({depth}).")

    def save_ratings(self, listing_id: int, ratings: dict[str, dict]) -> str:
        with self._changing("Not saved: ") as data:
            saved = set_ratings(data, listing_id, ratings, self.today(), cfg=self.cfg)
        _, r, _ = self._find(listing_id)
        n = len(saved)
        return f"Saved {n} rating{'' if n == 1 else 's'} for ID {listing_id}. {score_summary(r)}. {_verdict_line(r, self.cfg)}"

    def save_outside_figures(self, listing_id: int, figures: list[dict]) -> str:
        return self._save_outside(listing_id, figures, False)

    def _save_outside(self, listing_id: int, figures: list[dict], filed: bool) -> str:
        with self._changing("Not saved: ") as data:
            saved = set_outside(data, listing_id, figures, self.today(), self.cfg, filed=filed)
        _, r, _ = self._find(listing_id)
        keys = {(f["field"], f["source_url"], f["as_of"]) for f in saved}
        mine = [f for f in r.listing.outside if (f.field, f.source_url, f.as_of) in keys]
        used = [f for f in mine if f.used]
        n = len(saved)
        lines = [f"Saved {n} outside figure{'' if n == 1 else 's'} for ID {listing_id}."]
        if used:
            lines.append("Filled a blank: " + "; ".join(
                f"{outside_label(f.target)} ({f.chip})" for f in used) + ".")
        idle = [f for f in mine if not f.used]
        if idle:
            lines.append("Kept, not used (the listing has its own figure, or a better outside one does): "
                         + ", ".join(outside_label(f.field) for f in idle) + ".")
        lines.append(f"{score_summary(r)}. {_verdict_line(r, self.cfg)}")
        return " ".join(lines)

    def save_filed_figures(self, listing_id: int, figures: list[dict]) -> str:
        """Save figures built by code from filed accounts (see companies_house.filed_figures)."""
        return self._save_outside(listing_id, figures, True)

    def save_addbacks(self, listing_id: int, rows: list[dict], as_of: str = "") -> str:
        with self._changing("Not saved: ") as data:
            saved = set_addbacks(data, listing_id, rows, as_of, self.cfg, self.today())
        _, r, _ = self._find(listing_id)
        n = len(saved["rows"])
        lv = lender_view(r.listing.sde, r.listing.addbacks, self.cfg)
        lines = [f"Saved {n} add-back{'' if n == 1 else 's'} ({money(sum(x['amount'] for x in saved['rows']))}) "
                 f"for ID {listing_id}."]
        if lv.applied:
            lines.append(f"Earnings a lender would count: {money(lv.lender_sde)} (of {money(r.listing.sde)}).")
            if lv.rejected_total:
                lines.append(f"Lenders usually drop {money(lv.rejected_total)} of these.")
            if lv.needs_proof_total:
                lines.append(f"Without proof: {money(lv.strict_sde)}.")
        elif lv.flag:
            lines.append(lv.flag)
        lines.append(f"{score_summary(r)}. {_verdict_line(r, self.cfg)}")
        return " ".join(lines)

    def clear_addbacks(self, listing_id: int) -> str:
        with self._changing("Not changed: ") as data:
            had = any(e["id"] == listing_id and e.get("addbacks") for e in data["listings"])
            clear_addbacks(data, listing_id)
        if not had:
            return f"ID {listing_id} has no add-backs saved."
        return f"Cleared the add-backs on ID {listing_id}."

    def set_buyer_cash(self, amount: float | None) -> str:
        with self._changing("Not saved: ") as data:
            set_cash(data, amount, self.cfg.afford.max_cash)
        if amount is None:
            return "Removed the cash you can put in."
        return f"Saved the cash you can put in: {money(amount)}. It stays in your own portfolio."

    def buyer_cash(self) -> float | None:
        try:
            return get_cash(self.store.read(), self.cfg.afford.max_cash)
        except PortfolioError as e:
            raise ActionError(str(e), unavailable=getattr(e, "unavailable", False)) from None
        except OSError as e:
            raise ActionError(f"can't read the portfolio: {e.strerror}") from None

    def set_criteria(self, c: Criteria | None) -> str:
        """Save what the buyer is looking for (None or empty removes it). Display only."""
        with self._changing("Not saved: ") as data:
            set_criteria(data, c, self.cfg)
        if c is None or c.empty():
            return "Removed what you're looking for."
        parts = ", ".join(CRITERIA_WORDS[k] for k in CRITERIA_KEYS if k in criteria_to_dict(c))
        return (f"Saved what you're looking for ({parts}). Each listing now shows how it fits. "
                "It is display only and never changes a score. It stays in your own portfolio.")

    def criteria(self) -> Criteria | None:
        try:
            return get_criteria(self.store.read(), self.cfg)
        except PortfolioError as e:
            raise ActionError(str(e), unavailable=getattr(e, "unavailable", False)) from None
        except OSError as e:
            raise ActionError(f"can't read the portfolio: {e.strerror}") from None

    def save_dossier(self, listing_id: int, dossier: dict) -> str:
        with self._changing("Not saved: ") as data:
            saved = set_dossier(data, listing_id, dossier, self.today(), self.cfg)
        return (f"Saved the buyer's dossier for ID {listing_id}: {ANSWERS[saved['verdict']['answer']]}; "
                f"{one_line_summary(saved)}. It is display only and never changes a score.")

    def mark_gone(self, listing_id: int, gone: bool = True) -> str:
        with self._changing("Not changed: ") as data:
            entry = mark_gone(data, listing_id, gone, self.today())
        name = short(entry["fields"].get("name") or "(unnamed)")
        if gone:
            return f"ID {listing_id} {name}: marked no longer listed (since {entry['gone']})."
        return f"ID {listing_id} {name}: no longer marked as gone."

    def clear_fields(self, listing_id: int, fields: list[str]) -> str:
        with self._changing("Not changed: ") as data:
            done = clear_fields(data, listing_id, fields, today=self.today())
        who = f"#{listing_id} {short(done.name or '(unnamed)')}"
        blank = blank_words(done.already_blank)
        if not done.changes:
            return f"Nothing to clear: {blank} on {who}.\n{DISCLAIMER}"
        rank, r, total = self._find(listing_id)
        also = f" ({blank})" if blank else ""
        head = f"Cleared {short(cleared_list(done.changes), 300)} on {who}{also}."
        return "\n".join([head, *self._screen_lines(rank, r, total)])

    def remove(self, listing_id: int) -> str:
        with self._changing() as data:
            entry = remove(data, listing_id, self.today())
        return (f"Removed ID {listing_id}: {short(entry['fields'].get('name') or '(unnamed)')}. "
                f"It is archived; undo with restore_listing(listing_id={listing_id}).")

    def restore(self, listing_id: int) -> str:
        with self._changing() as data:
            entry = restore(data, listing_id)
        return f"Restored ID {listing_id}: {short(entry['fields'].get('name') or '(unnamed)')}."

    # --- the queue: pages saved from the browser, waiting for Claude to screen ---

    def _read(self) -> dict:
        try:
            return self.store.read()
        except PortfolioError as e:
            raise ActionError(str(e), unavailable=getattr(e, "unavailable", False)) from None
        except OSError as e:
            raise ActionError(f"can't read the portfolio: {e.strerror}") from None

    def queue_add(self, url: str, title: str, text: str) -> Queued:
        with self._changing("Not saved: ") as data:
            try:
                r = queue_add(data, url, title, text, self.today(), self.cfg.queue)
            except QueueFull as e:
                raise ActionError(str(e)) from None  # a full message with no prefix; nothing is saved
            count = len(data["queue"]["items"])
        n = f"{count} page{'' if count == 1 else 's'}"
        parts = [f"Saved for Claude. {n} waiting."]
        if r.replaced:
            parts.append("It was already in the queue, so the saved copy was updated.")
        if r.truncated:
            parts.append(f"Long page: only the first {self.cfg.queue.text_max_chars:,} characters were saved.")
        if r.saved_as is not None:
            parts.append(f"Already saved as #{r.saved_as}, Claude will re-check it.")
        return Queued(" ".join(parts), count, r.replaced, r.truncated, r.saved_as is not None)

    def queue_list(self) -> list[dict]:
        """Every waiting page, oldest first, without its text."""
        return queue_summaries(self._read())

    def queue_item(self, item_id: int) -> dict:
        """One waiting page, with its text."""
        try:
            return queue_item(self._read(), item_id)
        except PortfolioError as e:
            raise ActionError(str(e)) from None

    def queue_remove(self, item_id: int) -> str:
        with self._changing("Not changed: ") as data:
            gone = queue_remove(data, item_id)
        return f"Removed queued page {item_id}." if gone else f"Queued page {item_id} was already removed."
