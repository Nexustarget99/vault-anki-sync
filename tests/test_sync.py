"""What happens in Anki when cards change in the vault.

Most tests start with a note that is already synced. Its questions are "Question 1", "Question 2" ...
"""

import re

import pytest

from sync.config import MAX_CARDS, SLUG, TRASH_DECK

DECK = "Vault::IT"


@pytest.fixture
def synced_note(vault, anki, sync_vault):
    """Creates a note with this many cards, syncs it and gives every card a review history."""
    def create(cards):
        note = vault / "IT" / "Git.md"
        note.write_text("Text of the note.\n\n## Cards\n\n"
                        + "\n".join(f"Q: Git: Question {n}\nA: Answer {n}\n" for n in range(1, cards + 1)))
        sync_vault()
        anki.review_all()
        assert anki.numbers() == list(range(1, cards + 1))
        return note
    return create


def replace_card(note, number, new=""):
    """Swap a card in the file, including its number line, for new text."""
    old = re.compile(rf"Q: Git: Question {number}\nA: Answer {number}\n<!-- card:{number} -->\n")
    text, found = old.subn(new, note.read_text())
    assert found == 1
    note.write_text(text)


def assert_finished(anki, sync_vault):
    """No blank cards, no temporary deck, and another sync has nothing to do."""
    assert all(anki.question(n) for n in anki.numbers())
    assert TRASH_DECK not in anki.decks
    success, text = sync_vault()
    assert success and "Nothing to do" in text


def test_replaced_card_is_deleted_and_the_new_one_starts_fresh(synced_note, anki, sync_vault):
    note = synced_note(7)
    replace_card(note, 2, "Q: Git: Something else\nA: New\n")

    success, _ = sync_vault()

    assert success
    assert anki.numbers() == [1, 3, 4, 5, 6, 7, 8]
    assert anki.question(8) == "Git: Something else"
    assert anki.card(8)["reps"] == 0
    assert anki.card(1)["reps"] == 5
    assert_finished(anki, sync_vault)


def test_deleted_card_is_deleted_and_the_others_keep_their_history(synced_note, anki, sync_vault):
    note = synced_note(4)
    replace_card(note, 3)

    success, _ = sync_vault()

    assert success
    assert anki.numbers() == [1, 2, 4]
    assert all(c["reps"] == 5 and c["deckName"] == DECK for c in anki.cards.values())
    assert_finished(anki, sync_vault)


def test_old_blank_card_is_cleaned_up(synced_note, anki, sync_vault):
    note = synced_note(3)
    replace_card(note, 2)
    blank = anki.card(2)
    blank["queue"] = -1
    anki.notes[blank["note"]]["fields"].update({"Question 2": "", "Answer 2": ""})

    sync_vault(dry_run=True)
    assert anki.numbers() == [1, 2, 3]  # a dry run changes nothing

    success, text = sync_vault()

    assert success and "1 blank card cleaned up" in text
    assert anki.numbers() == [1, 3]
    assert_finished(anki, sync_vault)


def test_card_can_be_replaced_in_a_full_note(synced_note, anki, sync_vault):
    note = synced_note(MAX_CARDS)
    replace_card(note, 5, "Q: Git: Something else\nA: New\n")

    success, text = sync_vault()

    assert success
    assert "1 new card, 1 removed card" in text and "1 card to delete" in text
    assert len(anki.cards) == MAX_CARDS
    assert anki.question(5) == "Git: Something else"
    assert anki.card(5)["reps"] == 0
    assert anki.card(4)["reps"] == 5
    assert_finished(anki, sync_vault)


def test_nothing_is_deleted_if_the_temporary_deck_holds_another_card(synced_note, anki, sync_vault):
    note = synced_note(3)
    # Someone moved a card of their own into the deck that the script wants to delete.
    foreign = anki.add_card(note_id=1, number=1, deck=TRASH_DECK)
    replace_card(note, 2)

    success, text = sync_vault()

    assert not success and "holds other cards" in text
    assert foreign in anki.cards
    assert "deleteDecks" not in anki.calls
    assert anki.card(2)["queue"] == -1  # the blank card is suspended, so it doesn't come up


def test_failed_deletion_is_repaired_by_the_next_sync(synced_note, anki, sync_vault):
    note = synced_note(3)
    replace_card(note, 1)
    anki.broken = "deleteDecks"

    success, text = sync_vault()
    assert not success and "still in Anki" in text
    assert anki.card(1)["queue"] == -1

    anki.broken = None
    success, _ = sync_vault()

    assert success
    assert anki.numbers() == [2, 3]
    assert anki.card(2)["deckName"] == DECK
    assert_finished(anki, sync_vault)


def test_reworded_card_keeps_its_history(synced_note, anki, sync_vault):
    note = synced_note(3)
    note.write_text(note.read_text().replace("Question 2", "A better question 2"))

    success, _ = sync_vault()

    assert success
    assert anki.question(2) == "Git: A better question 2"
    assert anki.card(2)["reps"] == 5
    assert "deleteDecks" not in anki.calls
    assert_finished(anki, sync_vault)


def test_note_goes_when_its_last_card_is_removed(synced_note, anki, sync_vault):
    note = synced_note(1)
    assert anki.notes[anki.card(1)["note"]]["tags"] == [SLUG]
    replace_card(note, 1)

    success, _ = sync_vault()

    assert success
    assert not anki.notes and not anki.cards
    assert "anki:" not in note.read_text()
    assert_finished(anki, sync_vault)


def test_table_opened_in_anki_is_not_a_change(vault, anki, sync_vault):
    """Anki's editor adds <tbody> to tables as soon as a note is opened there."""
    note = vault / "IT" / "Tables.md"
    note.write_text("| A | B |\n|---|---|\n| 1 | 2 |\n\n## Cards\n\nQ: Git: Question\nA: Answer\n")
    sync_vault()

    fields = next(iter(anki.notes.values()))["fields"]
    assert "<table>" in fields["Context"]
    if "<tbody>" not in fields["Context"]:
        fields["Context"] = fields["Context"].replace("<table>", "<table><tbody>").replace("</table>", "</tbody></table>")

    assert_finished(anki, sync_vault)


def test_images_are_copied_to_anki(vault, anki, sync_vault):
    (vault / "Images").mkdir()
    (vault / "Images" / "branch.png").write_bytes(b"first version")
    note = vault / "IT" / "Images.md"
    note.write_text("![[branch.png|200]]\n\n![Same picture](../Images/branch.png)\n\n![[lost.png]]\n\n"
                    "## Cards\n\nQ: Git: What does ![[branch.png]] show?\nA: A branch\n")

    _, text = sync_vault()

    [(name, content)] = anki.media.items()  # one picture, copied once
    assert content == b"first version"
    fields = next(iter(anki.notes.values()))["fields"]
    assert f'<img src="{name}" width="200">' in fields["Context"]
    assert fields["Context"].count(name) == 2
    assert f'<img src="{name}">' in fields["Question 1"]
    assert "picture not found: lost.png" in text

    # A changed picture gets a new name, so that Anki doesn't show the old one.
    (vault / "Images" / "branch.png").write_bytes(b"second version")
    sync_vault()
    assert sorted(anki.media.values()) == [b"first version", b"second version"]
    assert name not in fields["Context"]
    assert_finished(anki, sync_vault)
