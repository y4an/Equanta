"""Reads config.toml's own comments into a tag and a note per setting.

The Settings page shows each setting beside where its value came from. That
words live in the comments, so this reads them instead of keeping a copy.
Pure: text in, dict out. Keys are dotted config names ("loan_rate.prime_rate");
a table's own note is under its name ("weights").
"""

import re

SOURCED, CHOICE, ASSUMPTION, SPEC = "Sourced", "Your choice", "Assumption", "From the spec"

# Words that mark a comment as naming a source. Only a comment that has none
# of the markers below and one of these is "Sourced"; a plain description has no tag.
SOURCE_HINTS = re.compile(
    r"\b(SBA|Companies House|WSJ|BLS|RFC|NerdWallet|Lendio|BizBuySell|hyperresearch|calk-usa|bigideasdb|lenders typically"
    r"|Fed G\.5A|IMF|SAMA|CBUAE)\b",
    re.IGNORECASE,
)
# the marker for a value taken from the original v0.1 screening spec
_SPEC = re.compile(r"FROM THE SPEC:?(\s*the original v0\.1 screening spec\.?)?", re.IGNORECASE)
_CHOICE = re.compile(r"OWNER'S CHOICE|YOUR VIEW|\byour\b[^.;]{0,40}\bchoice\b", re.IGNORECASE)
_CHOSEN_ON = re.compile(r"OWNER'S CHOICE\s*\((\d{4}-\d{2}-\d{2})\)[.:]?\s*(\w?)")
_HEADER = re.compile(r"^\[\[?\s*([^\]]+?)\s*\]\]?$")
_KEY = re.compile(r'^([A-Za-z0-9_-]+|"[^"]*")\s*=')


def _split_comment(line: str) -> tuple[str, str]:
    """(code, comment text) of one line, ignoring a # inside a quoted string."""
    quote = ""
    for i, ch in enumerate(line):
        if quote:
            if ch == quote:
                quote = ""
        elif ch in "\"'":
            quote = ch
        elif ch == "#":
            return line[:i], line[i + 1:]
    return line, ""


def _section_name(raw: str) -> str:
    # [industries."pest control"] -> industries.pest control
    return ".".join(part.strip().strip('"') for part in re.findall(r'"[^"]*"|[^.\s"]+', raw))


def _tag(text: str, choice: bool = True) -> str:
    if "ASSUMPTION" in text:
        return ASSUMPTION
    if _SPEC.search(text):
        return SPEC
    if choice and _CHOICE.search(text):
        return CHOICE
    if SOURCE_HINTS.search(text):
        return SOURCED
    return ""


def _clean(text: str) -> str:
    # the tag says what the marker words say, so they leave the text
    def chosen(m: re.Match) -> str:
        return f"Chosen {m.group(1)}. {m.group(2).upper()}"

    text = _CHOSEN_ON.sub(chosen, text)
    text = _SPEC.sub("", text)
    text = re.sub(r"OWNER'S CHOICE:?|YOUR VIEW|ASSUMPTION:?", "", text)
    return " ".join(text.split()).strip(" ;")


def notes_from_toml(text: str) -> dict[str, tuple[str, str]]:
    """Dotted config key -> (tag, note). The tag is "Sourced", "Your choice",
    "From the spec", "Assumption" or "" (a plain description). A table whose own note is an
    assumption gives that tag to every key in it that has none."""
    notes: dict[str, tuple[str, str]] = {}
    keys: dict[str, list[str]] = {}  # table -> its keys, in order
    section = ""
    started = False  # the opening comment block describes the file, not a table
    block: list[str] = []  # a comment block at the left edge, waiting for a header
    current: tuple[str, list[str], bool] | None = None  # key being read, its comment lines, may be a choice

    def flush() -> None:
        nonlocal current
        if current is not None:
            key, lines, choice = current
            joined = " ".join(" ".join(c.split()) for c in lines if c.strip())
            if joined and key not in notes:
                notes[key] = (_tag(joined, choice), _clean(joined))
        current = None

    for line in text.splitlines():
        stripped = line.strip()
        if not stripped:
            flush()
            continue
        if stripped.startswith("#"):
            if line[0] in " \t" and current is not None:
                current[1].append(stripped[1:])  # continues the comment above
            else:
                flush()
                if started:
                    block.append(stripped[1:])
            continue
        code, comment = _split_comment(line)
        header = _HEADER.match(code.strip())
        if header:
            flush()
            started = True
            section = _section_name(header.group(1))
            keys.setdefault(section, [])
            lines = block + ([comment] if comment.strip() else [])
            # a block above a table lists sources; a "your view" inside it is about the columns
            current = (section, lines, not block)
            block = []
            continue
        key = _KEY.match(code.strip())
        if key:
            flush()
            started = True
            block = []
            name = key.group(1).strip('"')
            full = f"{section}.{name}" if section else name
            keys.setdefault(section, []).append(full)
            current = (full, [comment] if comment.strip() else [], True)
    flush()

    for table, members in keys.items():
        tag = notes.get(table, ("", ""))[0]
        if tag == ASSUMPTION:
            for full in members:
                t, body = notes.get(full, ("", ""))
                notes[full] = (t or ASSUMPTION, body)
    return notes
