"""Compares the vault with Anki and works out what has to change. Changes nothing itself."""

import html
import re
import unicodedata
from dataclasses import dataclass, field

from sync.anki import FIELDS
from sync.config import NAME, ROOT_DECK, SKIP_TAG, SLOTS, SLUG, SyncError
from sync.markdown import Converter, esc, strip_comments
from sync.notes import Note, NoteError, image_finder, is_excluded, parse_cards, read_vault

# Deleting more than this needs an extra confirmation.
SAFE_DELETIONS = 10
SAFE_SHARE = 0.2


def deck_for(rel):
    folders = [re.sub(r"^[A-Z]?\d+_", "", f).replace("::", ":") for f in rel.parent.parts]
    return "::".join([ROOT_DECK] + folders)


@dataclass
class Change:
    note: Note
    deck: str
    fields: dict
    tags: list
    images: dict
    slots: dict                 # A: line index -> card number
    is_new: bool = False
    was_missing: bool = False
    restored: bool = False
    fields_changed: bool = False
    text_changed: bool = False
    tags_changed: bool = False
    added: list = field(default_factory=list)
    reused: list = field(default_factory=list)
    edited: list = field(default_factory=list)
    removed: list = field(default_factory=list)
    replaced: list = field(default_factory=list)  # deleted, but a new card takes over the number
    blank: list = field(default_factory=list)     # emptied by an earlier run, still in Anki
    move: list = field(default_factory=list)      # card ids in another deck
    old_deck: str = ""

    def __bool__(self):
        return bool(self.is_new or self.fields_changed or self.tags_changed or self.move
                    or self.restored or self.removed or self.blank
                    or any(c.slot is None for c in self.note.cards))


def restore_slots(cards, live, old, converter):
    """Find the numbers of cards whose number line was lost, by their unchanged question.

    That happens when a synced file is replaced by an older version from Git.
    """
    found = False
    for c in cards:
        if c.slot is None:
            question = unicodedata.normalize("NFC", converter.inline(c.question))
            taken = {k.slot for k in cards}
            match = next((n for n in sorted(live - taken) if old[f"Question {n}"] == question), None)
            if match:
                c.slot, found = match, True
    return found


def assign_slots(cards, in_anki):
    """Give each new card a number: first one never used, then one that was emptied."""
    used = {c.slot for c in cards if c.slot}
    free = [n for n in SLOTS if n not in used]
    free.sort(key=lambda n: (n in in_anki, n))
    return {c.line: c.slot or free.pop(0) for c in cards}


def plan_note(note, state, vault, find_image):
    converter = Converter(vault.name, find_image)
    existing = state.notes.get(note.note_id)
    in_anki = state.cards.get(note.note_id, {}) if existing else {}
    was_missing = bool(note.note_id and not existing)
    if was_missing:
        for c in note.cards:
            c.slot = None
    restored = False
    if existing:
        old = {k: v["value"] for k, v in existing["fields"].items()}
        restored = restore_slots(note.cards, state.live(note.note_id), old, converter) or note.lost_id
    slots = assign_slots(note.cards, in_anki)

    fields = dict.fromkeys(FIELDS, "")
    fields["Title"] = esc(note.title)
    fields["Context"] = converter.blocks(strip_comments(note.context))
    fields["Source"] = html.escape(converter.obsidian_link(note.rel.with_suffix("").as_posix()))
    for c in note.cards:
        fields[f"Question {slots[c.line]}"] = converter.inline(c.question)
        fields[f"Answer {slots[c.line]}"] = converter.inline(c.answer)
    fields = {k: unicodedata.normalize("NFC", v) for k, v in fields.items()}
    for name in converter.missing_images:
        note.warnings.append(f"picture not found: {name}")

    ours = [SLUG] + ([f"{SLUG}::{note.kind}"] if note.kind else [])
    change = Change(note, deck_for(note.rel), fields, ours, converter.images, slots,
                    is_new=not existing, was_missing=was_missing, restored=restored)
    if not existing:
        change.added = sorted(slots.values())
        return change

    # Keep tags that Anki or the user added, such as leech or marked.
    others = [t for t in existing["tags"] if t.lower() != SLUG and not t.lower().startswith(f"{SLUG}::")]
    change.tags = others + ours
    change.tags_changed = sorted(change.tags) != sorted(existing["tags"])

    live = state.live(note.note_id)
    new_slots = {slots[c.line] for c in note.cards if c.slot is None}
    for n in SLOTS:
        now, before = fields[f"Question {n}"], old[f"Question {n}"]
        if now and (n in new_slots or n not in live):
            (change.reused if n in in_anki else change.added).append(n)
            if n in live:
                change.replaced.append(n)
        elif now and (now != before or fields[f"Answer {n}"] != old[f"Answer {n}"]):
            change.edited.append(n)
        elif not now and n in live:
            change.removed.append(n)
        elif not now and n in in_anki:
            change.blank.append(n)
    change.fields_changed = fields != old
    change.text_changed = any(fields[k] != old[k] for k in ("Title", "Context"))
    # Blank cards are about to be deleted, so it doesn't matter where they are.
    misplaced = [c for n, c in in_anki.items() if fields[f"Question {n}"] and c["deckName"] != change.deck]
    change.move = [c["cardId"] for c in misplaced]
    if misplaced:
        change.old_deck = misplaced[0]["deckName"]
    return change


@dataclass
class Plan:
    changes: list
    deletions: list      # Anki note IDs
    emptied: list        # notes whose ID must go, because they have no cards any more
    unfinished: list
    problems: list       # (note, message)
    unchanged: int
    deleted_cards: int
    total_cards: int


def make_plan(vault, state):
    notes = read_vault(vault)
    by_id = {}
    for note in notes:
        if note.note_id:
            by_id.setdefault(note.note_id, []).append(note)
    find_image = image_finder(vault)
    plan = Plan([], [], [], [], [], 0, 0, sum(len(state.live(i)) for i in state.notes))
    keep = set()  # IDs that must stay in Anki
    link_maker = Converter(vault.name, find_image)
    by_source = {info["fields"]["Source"]["value"]: i for i, info in state.notes.items()}

    for note in notes:
        if is_excluded(note.rel) or note.unfinished:
            keep.add(note.note_id)
            if note.unfinished and not is_excluded(note.rel):
                plan.unfinished.append(note)
            continue
        if len(by_id.get(note.note_id, [])) > 1:
            keep.add(note.note_id)
            others = ", ".join(str(n.rel) for n in by_id[note.note_id] if n is not note)
            plan.problems.append((note, f'has the same Anki ID as {others}. Delete the "anki:" line in the copy.'))
            continue
        try:
            parse_cards(note)
        except NoteError as e:
            keep.add(note.note_id)
            plan.problems.append((note, str(e)))
            continue
        if note.cards and note.note_id is None:
            lost = by_source.get(html.escape(link_maker.obsidian_link(note.rel.with_suffix("").as_posix())))
            if lost and lost not in by_id:
                note.note_id, note.lost_id = lost, True
        if not note.cards:
            if note.note_id:
                plan.emptied.append(note)
            continue
        keep.add(note.note_id)
        change = plan_note(note, state, vault, find_image)
        if change:
            plan.changes.append(change)
        else:
            plan.unchanged += 1

    plan.deletions = sorted(set(state.notes) - keep)
    plan.deleted_cards = (sum(len(state.live(i)) for i in plan.deletions)
                          + sum(len(c.removed + c.replaced) for c in plan.changes))

    missing = [c for c in plan.changes if c.was_missing]
    if len(missing) >= 5 and len(missing) > len(by_id) / 2:
        raise SyncError(f"{len(missing)} of {len(by_id)} synced notes are missing in Anki. Is the right Anki profile "
                        "open? Nothing was changed. If you deleted them on purpose, remove the "
                        '"anki:" lines from those notes.')
    return plan


def count(n, word):
    return f"{n} {word}" + ("" if n == 1 else "s")


def show_plan(plan, state):
    def line(kind, text):
        print(f"  {kind:<8} {text}")

    print("\nPlan")
    for c in plan.changes:
        where = f"{c.note.title}  [{c.deck}]"
        if c.is_new:
            again = ", was deleted in Anki" if c.was_missing else ""
            line("new", f"{where}  {count(len(c.added), 'card')}{again}")
            continue
        parts = []
        if c.added or c.reused:
            parts.append(count(len(c.added) + len(c.reused), "new card"))
        if c.edited:
            parts.append(count(len(c.edited), "changed card"))
        if c.removed or c.replaced:
            parts.append(count(len(c.removed + c.replaced), "removed card"))
        if c.blank:
            parts.append(count(len(c.blank), "blank card") + " cleaned up")
        if c.text_changed:
            parts.append("note text")
        if c.move:
            parts.append(f"moved from {c.old_deck}")
        if c.restored:
            parts.append("lost ID restored")
        line("change", f"{where}  {', '.join(parts) or 'small update'}")
    for note_id in plan.deletions:
        title = html.unescape(state.notes[note_id]["fields"]["Title"]["value"])
        line("delete", f"{title}  {count(len(state.live(note_id)), 'card')}")
    if state.has_model and state.design_changed:
        line("design", "new card design")
    print(f"  {count(len(plan.changes), 'note')} to write, {count(plan.deleted_cards, 'card')} to delete, "
          f"{count(plan.unchanged, 'note')} unchanged")

    if plan.unfinished:
        print(f"\nSkipped, tagged #{SKIP_TAG}")
        for note in plan.unfinished:
            print(f"  {note.title}")
    warnings = [(c.note, w) for c in plan.changes for w in c.note.warnings]
    if warnings:
        print("\nWorth a look, but synced anyway")
        for note, text in warnings:
            print(f"  {note.title}: {text}")
    if plan.problems:
        print("\nNot synced, please fix")
        for note, text in plan.problems:
            print(f"  {note.rel}: {text}")


def confirm(plan):
    risky = plan.deleted_cards > SAFE_DELETIONS or (
        plan.deleted_cards >= 5 and plan.deleted_cards > SAFE_SHARE * plan.total_cards)
    if risky:
        print(f"\nThis deletes {plan.deleted_cards} of your {plan.total_cards} {NAME} cards, with their review history.")
        return input('Type "delete" to go ahead, anything else to stop: ').strip().lower() == "delete"
    return input("\nApply this? (y/n) ").strip().lower() in ("y", "yes", "j", "ja")
