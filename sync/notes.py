"""Reads the notes in the vault and writes Anki IDs into them. The only part that changes the vault."""

import os
import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

from sync.config import EXCLUDED, MAX_CARDS, SKIP_TAG, SLOTS, SyncError
from sync.markdown import CODE_SPAN, FENCE, read_fence

NOTE_ID = re.compile(r"anki:\s*[\"']?(\d+)[\"']?\s*")
CARD_ID = re.compile(r"<!--\s*card:\s*(\d+)\s*-->")


class NoteError(SyncError):
    """A problem with one note. The other notes still sync."""


@dataclass
class Card:
    question: str
    answer: str
    line: int          # index of the A: line
    slot: int | None   # number in the note, None for a new card


@dataclass
class Note:
    path: Path
    rel: Path
    raw: str
    note_id: int | None = None
    kind: str | None = None
    lost_id: bool = False      # the ID was found in Anki, not in the file
    unfinished: bool = False
    context: list = field(default_factory=list)
    cards: list | None = None  # None: no "## Cards" heading
    warnings: list = field(default_factory=list)

    @property
    def title(self):
        return self.path.stem


def split_lines(raw):
    return raw.replace("\r\n", "\n").split("\n")


def frontmatter_end(lines):
    """Index of the closing ---, or None if the note has no frontmatter."""
    if lines and lines[0].rstrip() == "---":
        for n in range(1, len(lines)):
            if lines[n].rstrip() == "---":
                return n
    return None


def outside_code(lines, start):
    """Yield (index, line) for every line that is not in a code block."""
    n = start
    while n < len(lines):
        if FENCE.match(lines[n]):
            _, n = read_fence(lines, n)
        else:
            yield n, lines[n]
            n += 1


def read_note(path, vault):
    """Read what every note needs, even one that is skipped: its ID and its tags."""
    try:
        raw = path.read_bytes().decode("utf-8-sig")
    except (OSError, UnicodeDecodeError) as e:
        raise SyncError(f"Can't read {path}: {e}") from e
    note = Note(path, path.relative_to(vault), raw)
    lines = split_lines(raw)
    end = frontmatter_end(lines)
    body = 0
    if end is not None:
        body = end + 1
        in_tags = False
        for line in lines[1:end]:
            if m := NOTE_ID.fullmatch(line):
                note.note_id = int(m.group(1))
            if m := re.fullmatch(r"type:\s*[\"']?(macro|micro)[\"']?\s*", line):
                note.kind = m.group(1)
            if re.match(r"tags?:", line):
                in_tags = True
            elif re.match(r"\S", line) and not line.startswith("-"):
                in_tags = False
            if in_tags and re.search(rf"(?<![\w/-])#?{SKIP_TAG}(?![\w/-])", line, re.I):
                note.unfinished = True
    for _, line in outside_code(lines, body):
        if re.search(rf"(?<![\w/#&])#{SKIP_TAG}(?![\w/-])", CODE_SPAN.sub("", line), re.I):
            note.unfinished = True
    return note


def parse_cards(note):
    """Fill in note.context and note.cards. Raises NoteError if a card is broken."""
    lines = split_lines(note.raw)
    end = frontmatter_end(lines)
    body = 0 if end is None else end + 1

    def fail(n, message):
        raise NoteError(f"line {n + 1}: {message}")

    heading = None
    for n, line in outside_code(lines, body):
        if line.rstrip() == "## Cards":
            heading = n
            break
        if re.fullmatch(r"#{1,6}\s*cards?:?\s*", line, re.I):
            fail(n, 'write this heading exactly as "## Cards".')
        if re.match(r"Q:\s*\S", line):
            fail(n, 'this Q: line is not below a "## Cards" heading.')

    context = lines[body:heading]
    while context and not context[0].strip():
        context.pop(0)
    if context and re.fullmatch(rf"#\s+{re.escape(note.title)}\s*", context[0], re.I):
        context.pop(0)
    note.context = context
    if heading is None:
        note.cards = None
        return

    cards, question, q_line = [], None, 0
    for n in range(heading + 1, len(lines)):
        line = lines[n].strip()
        if not line:
            continue
        slot = CARD_ID.fullmatch(line)
        if line.startswith("Q:"):
            if question is not None:
                fail(q_line, "this Q: has no A: line.")
            question, q_line = line[2:].strip(), n
        elif line.startswith("A:"):
            if question is None:
                fail(n, "this A: has no Q: line above it.")
            answer = line[2:].strip()
            if bool(question) != bool(answer):
                fail(n, "the question or the answer is empty.")
            if question:
                cards.append(Card(question, answer, n, None))
            question = None
        elif slot and question is None and cards and cards[-1].slot is None and n == cards[-1].line + 1:
            cards[-1].slot = int(slot.group(1))
        elif slot:
            fail(n, "this card number doesn't belong to a card. Delete the line.")
        else:
            fail(n, f'below "## Cards" every line must start with Q: or A:. Found: {line[:50]}')
    if question:
        fail(q_line, "this Q: has no A: line.")
    if len(cards) > MAX_CARDS:
        raise NoteError(f"{len(cards)} cards, but a note can have at most {MAX_CARDS}. Split it or remove some.")
    slots = [c.slot for c in cards if c.slot is not None]
    if any(s not in SLOTS for s in slots):
        raise NoteError(f"a card number is not between 1 and {MAX_CARDS}.")
    if len(slots) != len(set(slots)):
        raise NoteError("two cards have the same card number. Delete the number of the newer card.")
    if slots and note.note_id is None:
        # Cards that were moved here from another note start as new cards.
        for c in cards:
            c.slot = None
    note.cards = cards


def write_ids(note, note_id, slots):
    """Write the Anki ID and card numbers into the file. slots: {A: line index: number}."""
    if note.path.read_bytes().decode("utf-8-sig") != note.raw:
        raise NoteError("the file changed while the script was running. Run the sync again.")
    newline = "\r\n" if "\r\n" in note.raw else "\n"
    lines = split_lines(note.raw)
    for n in range(len(lines) - 1, -1, -1):
        if n in slots:
            line = f"<!-- card:{slots[n]} -->"
            if n + 1 < len(lines) and CARD_ID.fullmatch(lines[n + 1].strip()):
                lines[n + 1] = line
            else:
                lines.insert(n + 1, line)
    if n_id := set_note_id(lines, note_id):
        lines = n_id
    raw = newline.join(lines)
    if raw == note.raw:
        return False
    temp = note.path.with_name(f".{note.path.name}.tmp")
    temp.write_bytes(raw.encode("utf-8"))
    os.chmod(temp, note.path.stat().st_mode)
    temp.replace(note.path)
    note.raw = raw
    return True


def set_note_id(lines, note_id):
    end = frontmatter_end(lines)
    if end is None:
        return ["---", f"anki: {note_id}", "---"] + lines if note_id else lines
    head = [line for line in lines[1:end] if not NOTE_ID.fullmatch(line)]
    if note_id:
        head.append(f"anki: {note_id}")
    return ["---"] + head + lines[end:] if head else lines[end + 1:]


def read_vault(vault):
    if not (vault / ".obsidian").is_dir():
        raise SyncError(f"{vault} is not an Obsidian vault. Check 'vault' in config.toml.")
    notes = []
    for folder, folders, files in os.walk(vault):
        folders[:] = sorted(f for f in folders if not f.startswith("."))
        notes += [read_note(Path(folder) / f, vault) for f in sorted(files)
                  if f.endswith(".md") and not f.startswith(".")]
    return notes


def is_excluded(rel):
    return any(rel.parts[:len(Path(e).parts)] == Path(e).parts for e in EXCLUDED)


def image_finder(vault):
    index = {}
    for folder, folders, files in os.walk(vault):
        folders[:] = sorted(f for f in folders if not f.startswith("."))
        for f in files:
            if f.lower().endswith((".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".bmp")):
                index.setdefault(unicodedata.normalize("NFC", f), Path(folder) / f)

    def find(name):
        return index.get(unicodedata.normalize("NFC", Path(name).name))
    return find
