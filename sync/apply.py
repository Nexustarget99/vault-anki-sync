"""Carries out the plan. The only part that changes Anki."""

import base64

from sync.anki import NoConnection, anki, write_model
from sync.config import MODEL, ROOT_DECK, SLUG, TRASH_DECK, SyncError
from sync.notes import write_ids
from sync.plan import count


def upload_images(images, present):
    for name, path in images.items():
        if name not in present:
            data = base64.b64encode(path.read_bytes()).decode()
            anki("storeMediaFile", filename=name, data=data)
            present.add(name)


def apply_change(c, state, present):
    """Returns True if the file in the vault was changed."""
    upload_images(c.images, present)
    anki("createDeck", deck=c.deck)
    if c.is_new:
        note_id = anki("addNote", note={
            "deckName": c.deck, "modelName": MODEL, "fields": c.fields, "tags": c.tags,
            "options": {"allowDuplicate": True}})
        try:
            return write_ids(c.note, note_id, c.slots)
        except (OSError, SyncError):
            anki("deleteNotes", notes=[note_id])  # without its ID in the file it would be added twice
            raise

    note_id = c.note.note_id
    in_anki = state.cards.get(note_id, {})
    # Numbers go into the file first. If Anki then fails, the next run repairs it.
    written = write_ids(c.note, note_id, c.slots)
    if c.fields_changed:
        anki("updateNoteFields", note={"id": note_id, "fields": c.fields})
    if c.tags_changed:
        anki("updateNoteTags", note=note_id, tags=c.tags)
    for n in c.reused:
        # The number belonged to a deleted card, so the new card must not inherit its history.
        card = in_anki[n]["cardId"]
        anki("unsuspend", cards=[card])
        anki("forgetCards", cards=[card])
    for n in c.removed + c.blank:
        # delete_blank_cards() removes them at the end. Until then they must not come up.
        anki("suspend", cards=[in_anki[n]["cardId"]])
    if c.move or c.added:
        info = anki("notesInfo", notes=[note_id])[0]
        wrong = [k["cardId"] for k in anki("cardsInfo", cards=info["cards"]) if k["deckName"] != c.deck]
        if wrong:
            anki("changeDeck", cards=wrong, deck=c.deck)
    return written


def delete_blank_cards(cards):
    """Delete single cards. The rest of their note stays.

    AnkiConnect can delete a note or a deck, but not one card. So the cards are moved
    to a deck of their own, and that deck is deleted together with its cards.
    """
    def blank(card):
        return card and card["modelName"] == MODEL and not card["fields"][f"Question {card['ord'] + 1}"]["value"]

    if not all(blank(c) for c in anki("cardsInfo", cards=cards)):
        raise SyncError("A card that should be blank has a question. No blank card was deleted.")
    in_trash = f'deck:"{TRASH_DECK}"'
    if set(anki("findCards", query=in_trash)) - set(cards):
        raise SyncError(f'The deck "{TRASH_DECK}" holds other cards. Move them to another deck, '
                        "then run the sync again. No blank card was deleted.")
    anki("changeDeck", cards=cards, deck=TRASH_DECK)
    if set(anki("findCards", query=in_trash)) != set(cards):
        raise SyncError("Moving the blank cards did not work as expected. No blank card was deleted.")
    anki("deleteDecks", decks=[TRASH_DECK], cardsToo=True)


def apply_plan(plan, state):
    write_model(state)
    present = set(anki("getMediaFilesNames", pattern=f"{SLUG}-*"))
    done, written, failed, blanks = 0, 0, [], []
    for c in plan.changes:
        try:
            written += apply_change(c, state, present)
            done += 1
            blanks += [state.cards[c.note.note_id][n]["cardId"] for n in c.removed + c.blank]
        except NoConnection:
            print(f"\nLost the connection to Anki after {count(done, 'note')}. Run the sync again to finish.")
            raise
        except (OSError, SyncError) as e:
            failed.append((c.note, e))
    if plan.deletions:
        anki("deleteNotes", notes=plan.deletions)
    for note in plan.emptied:
        try:
            written += write_ids(note, None, {})
        except (OSError, SyncError) as e:
            failed.append((note, e))

    blank_error = None
    if blanks:
        try:
            delete_blank_cards(blanks)
        except NoConnection:
            raise
        except SyncError as e:
            blank_error = e

    print(f"\nDone. {count(done, 'note')} written, {count(plan.deleted_cards, 'card')} deleted.")
    if blank_error:
        print(f"  Blank cards are still in Anki, but suspended: {blank_error}")
    for note, e in failed:
        print(f"  Failed: {note.rel}: {e}")
    if written:
        print(f"\nThe script wrote Anki IDs into {count(written, 'file')} in your vault.")
        print("If your vault is in Git, commit this change.")
    burying_hint()
    return not failed and not blank_error


def burying_hint():
    """Cards of one note show each other's answers, so Anki should spread them over days."""
    off = set()
    for deck in anki("deckNames"):
        if deck == ROOT_DECK or deck.startswith(ROOT_DECK + "::"):
            config = anki("getDeckConfig", deck=deck)
            if config and not (config.get("new", {}).get("bury") and config.get("rev", {}).get("bury")):
                off.add(config.get("name", "?"))
    if off:
        print(f'\nTip: Anki may show cards of the same note on one day (preset: {", ".join(sorted(off))}).')
        print(f'In the options of the deck "{ROOT_DECK}", under Burying, switch on new and review siblings.')
