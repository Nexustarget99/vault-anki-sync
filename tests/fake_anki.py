"""A small stand-in for Anki with AnkiConnect. It keeps its notes and cards in memory.

It only knows the actions the script uses. The real Anki is never involved.
"""

import base64
import fnmatch
import itertools
import json
import re
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

from sync.anki import CSS, FIELDS, TEMPLATES
from sync.config import MODEL, SLOTS


class FakeAnki:
    def __init__(self):
        self.notes = {}  # note ID -> {"fields": ..., "tags": ...}
        self.cards = {}  # card ID -> the values AnkiConnect reports for a card
        self.decks = {"Default"}
        self.media = {}  # file name -> content
        self.calls = []     # names of all actions so far
        self.broken = None  # name of an action that should fail
        self.new_id = itertools.count(1000)

    # --- For the tests ---

    def add_card(self, note_id, number, deck):
        card_id = next(self.new_id)
        self.cards[card_id] = {"cardId": card_id, "note": note_id, "ord": number - 1, "queue": 0,
                               "reps": 0, "deckName": deck, "modelName": MODEL}
        return card_id

    def card(self, number):
        """The card with this number, or None. Only for tests with a single note."""
        return next((c for c in self.cards.values() if c["ord"] == number - 1), None)

    def question(self, number):
        return self.notes[self.card(number)["note"]]["fields"][f"Question {number}"]

    def numbers(self):
        return sorted(c["ord"] + 1 for c in self.cards.values())

    def review_all(self):
        """Give every card a review history."""
        for card in self.cards.values():
            card.update(reps=5, queue=2)

    # --- Actions of AnkiConnect ---

    def version(self):
        return 6

    def modelNames(self):
        return [MODEL]

    def modelFieldNames(self, modelName):
        return FIELDS

    def modelStyling(self, modelName):
        return {"css": CSS}

    def modelTemplates(self, modelName):
        return TEMPLATES

    def getMediaFilesNames(self, pattern):
        return fnmatch.filter(self.media, pattern)

    def storeMediaFile(self, filename, data):
        self.media[filename] = base64.b64decode(data)

    def deckNames(self):
        return sorted(self.decks)

    def getDeckConfig(self, deck):
        return {"name": "Default", "new": {"bury": True}, "rev": {"bury": True}}

    def createDeck(self, deck):
        self.decks.add(deck)

    def findNotes(self, query):
        return list(self.notes)

    def notesInfo(self, notes):
        return [{"noteId": n, "tags": self.notes[n]["tags"], "fields": self.field_values(n),
                 "cards": [c["cardId"] for c in self.cards.values() if c["note"] == n]} for n in notes]

    def cardsInfo(self, cards):
        return [{**self.cards[c], "fields": self.field_values(self.cards[c]["note"])} if c in self.cards else {}
                for c in cards]

    def findCards(self, query):
        deck = re.fullmatch(r'deck:"(.+)"', query).group(1)
        return [c["cardId"] for c in self.cards.values() if c["deckName"] == deck]

    def addNote(self, note):
        note_id = next(self.new_id)
        self.notes[note_id] = {"fields": dict(note["fields"]), "tags": note["tags"]}
        self.create_missing_cards(note_id, note["deckName"])
        return note_id

    def updateNoteFields(self, note):
        self.notes[note["id"]]["fields"].update(note["fields"])
        self.create_missing_cards(note["id"], "Default")

    def updateNoteTags(self, note, tags):
        self.notes[note]["tags"] = tags

    def suspend(self, cards):
        for c in cards:
            self.cards[c]["queue"] = -1

    def unsuspend(self, cards):
        for c in cards:
            self.cards[c]["queue"] = 0

    def forgetCards(self, cards):
        for c in cards:
            self.cards[c].update(reps=0, queue=0)

    def changeDeck(self, cards, deck):
        self.decks.add(deck)
        for c in cards:
            self.cards[c]["deckName"] = deck

    def deleteDecks(self, decks, cardsToo):
        """Like the real Anki: a note only goes when it has no cards left."""
        assert cardsToo is True
        for deck in decks:
            self.cards = {i: c for i, c in self.cards.items() if c["deckName"] != deck}
            self.decks.discard(deck)
        left = {c["note"] for c in self.cards.values()}
        self.notes = {i: n for i, n in self.notes.items() if i in left}

    def deleteNotes(self, notes):
        self.notes = {i: n for i, n in self.notes.items() if i not in notes}
        self.cards = {i: c for i, c in self.cards.items() if c["note"] not in notes}

    # --- Helpers ---

    def field_values(self, note_id):
        return {name: {"value": value} for name, value in self.notes[note_id]["fields"].items()}

    def create_missing_cards(self, note_id, deck):
        """Like the real Anki: every question that has no card yet gets one."""
        existing = {c["ord"] + 1 for c in self.cards.values() if c["note"] == note_id}
        for number in SLOTS:
            if self.notes[note_id]["fields"][f"Question {number}"] and number not in existing:
                self.add_card(note_id, number, deck)


def serve(anki):
    """Answer requests on a free port of this computer. Returns the server."""

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            action = request["action"]
            anki.calls.append(action)
            reply = {"result": None, "error": None}
            if action == anki.broken:
                reply["error"] = "broken for this test"
            else:
                try:
                    reply["result"] = getattr(anki, action)(**request["params"])
                except Exception as e:
                    reply["error"] = f"{type(e).__name__}: {e}"
            body = json.dumps(reply).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
    return server
