"""Where the portfolio lives. A store reads it and applies one change at a time."""

import contextlib
import copy
import datetime
import json
from collections.abc import Iterator
from pathlib import Path
from typing import ContextManager, Protocol

from . import portfolio
from .portfolio import FILE_NAME, PortfolioError


class ConflictError(PortfolioError):
    def __init__(self, message: str = "The portfolio changed while saving. Try again."):
        super().__init__(message)


def _dump(data: dict) -> str:
    return json.dumps(data, sort_keys=True)


class Store(Protocol):
    label: str  # shown in messages: a path, or "online"

    def read(self) -> dict: ...

    def change(self) -> ContextManager[dict]:
        """Yield the data. Save on a clean exit only if it was edited.
        Save nothing on an exception. Raise ConflictError if someone
        else saved in between."""
        ...

    def delete(self) -> None:
        """Remove this portfolio altogether (not just empty it). Safe to repeat."""
        ...


class FileStore:
    """The portfolio file in a folder. The folder lock rules out conflicts."""

    def __init__(self, folder: Path, cfg=None):
        self.folder = Path(folder)
        self.path = self.folder / FILE_NAME
        self.label = str(self.path)
        self.cfg = cfg  # the active config; a saved dossier is checked with the rules it was saved under

    def read(self) -> dict:
        return portfolio.load(self.path, self.cfg)

    @contextlib.contextmanager
    def change(self) -> Iterator[dict]:
        with portfolio.locked(self.folder):
            data = portfolio.load(self.path, self.cfg)
            before = _dump(data)
            yield data
            if _dump(data) != before:
                portfolio.save(self.path, data)

    def delete(self) -> None:
        # moved aside, never removed: it is the user's own file. An older backup is never overwritten.
        with portfolio.locked(self.folder):
            if not self.path.exists():
                return
            stem = f"portfolio.deleted-{datetime.date.today().isoformat()}"
            target, n = self.folder / f"{stem}.json", 1
            while target.exists():
                n += 1
                target = self.folder / f"{stem}-{n}.json"
            self.path.rename(target)


class MemoryStore:
    """A portfolio held in memory, with a version to catch overlapping changes."""

    label = "memory"

    def __init__(self, data: dict | None = None):
        self.doc = copy.deepcopy(data) if data is not None else portfolio.empty()
        self.version = 0

    def read(self) -> dict:
        return copy.deepcopy(self.doc)

    @contextlib.contextmanager
    def change(self) -> Iterator[dict]:
        started = self.version
        data = self.read()
        before = _dump(data)
        yield data
        if _dump(data) == before:
            return
        if self.version != started:
            raise ConflictError()
        self.doc = copy.deepcopy(data)
        self.version += 1

    def delete(self) -> None:
        self.doc = portfolio.empty()
        self.version += 1
