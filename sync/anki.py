"""Talks to Anki through AnkiConnect, and holds the design of the cards."""

import json
import urllib.error
import urllib.request

from sync.config import MAX_CARDS, MODEL, SLOTS, SyncError

ANKI_URL = "http://127.0.0.1:8765"


class NoConnection(SyncError):
    pass


# --- Card design ------------------------------------------------------------

FIELDS = ["Title", "Context", "Source"] + [f"{k} {n}" for n in SLOTS for k in ("Question", "Answer")]


def card_template(n):
    front = f'{{{{#Question {n}}}}}<div class="nx"><div class="question">{{{{Question {n}}}}}</div></div>{{{{/Question {n}}}}}'
    back = f"""<div class="nx">
<div class="question">{{{{Question {n}}}}}</div>
<hr id="answer">
<div class="answer">{{{{Answer {n}}}}}</div>
<div class="note">
<div class="title">{{{{Title}}}}</div>
{{{{Context}}}}
<div class="source"><a href="{{{{Source}}}}">Open in Obsidian</a></div>
</div>
</div>"""
    return {"Front": front, "Back": back}


TEMPLATES = {f"Card {n}": card_template(n) for n in SLOTS}

CSS = """.card {
  --text: #1f2328; --muted: #656d76; --line: #d0d7de; --code: #eff1f3; --link: #0969da;
  background: #ffffff; color: var(--text);
  font-family: system-ui, -apple-system, "Segoe UI", Roboto, sans-serif;
  font-size: 20px; line-height: 1.5; text-align: left; margin: 0; padding: 16px;
}
.card.nightMode, .card.night_mode, .nightMode .card, .night_mode .card {
  --text: #e6e8eb; --muted: #9aa4ae; --line: #3b424a; --code: #2b3036; --link: #6cb0ff;
  background: #1c1f23; color: var(--text);
}
.nx { max-width: 680px; margin: 0 auto; overflow-wrap: break-word; }
.answer { font-weight: 600; }
.nx hr, .nx hr#answer { height: 0; border: 0; border-top: 1px solid var(--line); background: none; margin: 16px 0; }
.note { margin-top: 28px; padding-top: 16px; border-top: 1px solid var(--line); font-size: 16px; }
.title { color: var(--muted); font-size: 14px; margin-bottom: 8px; }
.note p { margin: 0 0 12px; }
.note ul, .note ol { margin: 0 0 12px; padding-left: 24px; }
.note li > ul, .note li > ol { margin-bottom: 0; }
.note h3 { font-size: 17px; margin: 20px 0 8px; }
.note blockquote { margin: 0 0 12px; padding-left: 12px; border-left: 3px solid var(--line); }
.note table { border-collapse: collapse; margin-bottom: 12px; display: block; overflow-x: auto; }
.note th, .note td { border: 1px solid var(--line); padding: 4px 8px; }
.nx img { max-width: 100%; height: auto; }
code { font-family: ui-monospace, "DejaVu Sans Mono", Menlo, monospace; font-size: 0.9em; background: var(--code); padding: 2px 5px; border-radius: 4px; }
pre { background: var(--code); padding: 12px; border-radius: 6px; overflow-x: auto; margin: 0 0 12px; }
pre code { background: none; padding: 0; white-space: pre; overflow-wrap: normal; }
a { color: var(--link); text-decoration: none; }
.source { margin-top: 16px; font-size: 14px; }
"""


# --- Connection -------------------------------------------------------------

def anki(action, **params):
    body = json.dumps({"action": action, "version": 6, "params": params}).encode()
    request = urllib.request.Request(ANKI_URL, body, {"Content-Type": "application/json"})
    # Never send this through a proxy, Anki runs on this computer.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(request, timeout=60) as response:
            reply = json.load(response)
    except (OSError, urllib.error.URLError, json.JSONDecodeError) as e:
        raise NoConnection(f"Can't reach Anki. Open Anki, wait until your decks show, and try again. ({e})") from e
    if reply.get("error"):
        raise SyncError(f"Anki refused '{action}': {reply['error']}")
    return reply["result"]


class AnkiState:
    """What Anki holds for our note type at the start of the run."""

    def __init__(self):
        self.has_model = MODEL in anki("modelNames")
        self.notes, self.cards = {}, {}
        self.design_changed = False
        if not self.has_model:
            return
        in_anki = anki("modelFieldNames", modelName=MODEL)
        made_for = sum(name.startswith("Question ") for name in in_anki)
        if made_for != MAX_CARDS:
            raise SyncError(f'The note type "{MODEL}" in Anki was made for {made_for} cards per note, but max_cards '
                            f"in config.toml is {MAX_CARDS}. Set it back to {made_for}. Nothing was synced.")
        if in_anki != FIELDS:
            raise SyncError(f'The fields of the note type "{MODEL}" in Anki were changed. Nothing was synced.')
        self.design_changed = (anki("modelStyling", modelName=MODEL)["css"] != CSS
                               or anki("modelTemplates", modelName=MODEL) != TEMPLATES)
        for info in anki("notesInfo", notes=anki("findNotes", query=f'"note:{MODEL}"')):
            if info:
                self.notes[info["noteId"]] = info
        card_ids = [c for info in self.notes.values() for c in info["cards"]]
        for start in range(0, len(card_ids), 200):
            for card in anki("cardsInfo", cards=card_ids[start:start + 200]):
                if card:
                    self.cards.setdefault(card["note"], {})[card["ord"] + 1] = card

    def live(self, note_id):
        """Numbers of the cards that have a question, so not the emptied ones."""
        fields = self.notes[note_id]["fields"]
        return {n for n in self.cards.get(note_id, {}) if fields[f"Question {n}"]["value"]}


def write_model(state):
    if not state.has_model:
        anki("createModel", modelName=MODEL, inOrderFields=FIELDS, css=CSS,
             cardTemplates=[{"Name": name, **t} for name, t in TEMPLATES.items()])
    elif state.design_changed:
        anki("updateModelStyling", model={"name": MODEL, "css": CSS})
        anki("updateModelTemplates", model={"name": MODEL, "templates": TEMPLATES})
