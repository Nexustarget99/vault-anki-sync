# vault-anki-sync

Write your flashcards in Obsidian, at the end of the note they belong to, and sync them to Anki. When you edit or delete a card or move a note, the next sync does the same in Anki. Cards you only reword keep their review history.

## About this project

This is a personal utility script by Nexustarget99. It is part of my personal knowledge management system: I write my notes in Obsidian and learn them with Anki. The project serves that purpose, and it is also a learning exercise.

Claude wrote the code, so it is mostly vibe coded, but I am trying to understand what is going on. I decide what the script should do, question how it is built, run the tests and use it for my own cards. I haven't reviewed every line, so keep a backup and read the plan before you trust it with your collection.

You are welcome to use it, change it or take ideas from it. I maintain it for my own needs, so I can't promise support.

## How it looks

````markdown
A branch is a pointer to a commit. Creating one copies no files.

```bash
git switch -c new-idea
```

## Cards

Q: Git: Why is creating a branch fast, even in a huge repo?
A: It only creates a pointer

Q: Git: Which command creates a branch and switches to it?
A: `git switch -c <name>`
````

This note becomes one Anki note with two cards. The text above `## Cards` appears on the back of both, with a link that opens the note in Obsidian.

## Why one note with several cards

Cards about the same topic often give each other away. Anki can spread the cards of one note over several days, but only if it knows that they belong together. So one Obsidian note becomes one Anki note, with up to 10 cards.

## Before you start

**Back up your vault and your Anki collection.** In Anki, that is File > Create Backup.

- The script writes an ID into each note and a number below each card. It changes nothing else in your vault.
- It deletes cards in Anki when you delete them in Obsidian. It only touches notes of its own note type.
- **Several vaults need different names.** Give each vault its own `name` in its `config.toml`. With the same name, syncing one vault deletes the cards of the other, because their notes are missing in it.
- Obsidian is the only source. If you edit a synced card in Anki, the next sync overwrites your edit.

It shows a plan and asks before it changes anything.

## Setup

You need Python 3.11 or newer, and Anki with the add-on [AnkiConnect](https://ankiweb.net/shared/info/2055492159). There are no Python packages to install.

1. Download the project:

   ```bash
   git clone https://github.com/Nexustarget99/vault-anki-sync.git
   cd vault-anki-sync
   cp config.example.toml config.toml
   ```

2. Open `config.toml` and fill in your values. Choose `name` and `max_cards` before the first sync, because they can't be changed afterwards.
3. Open Anki and look at the plan. This changes nothing:

   ```bash
   python3 vault_anki_sync.py --dry-run
   ```

4. If the plan looks right, sync:

   ```bash
   python3 vault_anki_sync.py
   ```

5. In Anki, open the options of the new deck. Under Burying, switch on new and review siblings. Only then does Anki spread the cards of one note over several days.

On Linux, `python3 vault_anki_sync.py --install-launcher` puts an icon on your desktop and in the menu.

## Writing cards

- The heading is exactly `## Cards`. Everything below it is cards.
- `Q:` and `A:` are one line each.
- The folder of a note decides its deck. Numbers in front of a folder name, as in `10_IT`, are left out.
- The script adds `anki: ...` at the top of the note and `<!-- card:1 -->` below each card. Don't type, change or copy them.
- `#unfinished` anywhere in a note skips it. Cards that are already in Anki stay as they are.
- Code, tables, lists, images, formulas and links between notes work in the text. Images from your vault are copied to Anki.
- `type: macro` or `type: micro` at the top of a note is optional. It becomes a tag in Anki, such as `vault::macro`.

## What happens when you ...

| Change in Obsidian | Result in Anki |
|---|---|
| Edit the text, a question or an answer | Updated, history kept |
| Rename or move the note | The deck follows the folder, history kept |
| Delete a card | The card is deleted |
| Delete the note | All its cards are deleted |
| Rewrite a card so it asks something else | Delete its `<!-- card:1 -->` line, then it starts as a new card |
| Move a card to another note | Delete its `<!-- card:1 -->` line, then it starts as a new card |
| Write more cards than `max_cards` | The note isn't synced until you split it or remove some |

If a sync would delete more than 10 cards, or at least 5 and more than a fifth of all your cards, you have to type `delete` instead of `y`.

## If something goes wrong

- **Can't reach Anki:** Anki is closed, or AnkiConnect is switched off.
- **Same Anki ID in two notes:** you copied a note. Delete the `anki:` line in the copy.
- **The IDs are gone from your notes**, for example after restoring an older version: run the script. It recognises notes by their path and cards by their question.
- **Blank cards are still in Anki:** they are suspended, so they don't come up. The next sync tries to delete them again.

For anything else, please open an issue with the text the script printed.

## Limits

- Used on Linux only, with Python 3.12. Windows and macOS are untested.
- A question or an answer can't run over several lines.
- Embedded notes, PDFs, audio and video don't work. The card then says "Image not found".
- Cards only go from Obsidian to Anki, never back.

## For developers

| File | Job |
|---|---|
| `vault_anki_sync.py` | Start, options, desktop icon |
| `sync/config.py` | Reads and checks the settings |
| `sync/markdown.py` | Turns Obsidian text into HTML |
| `sync/notes.py` | Reads the notes and writes the IDs. The only part that changes the vault |
| `sync/anki.py` | Talks to Anki, holds the card design |
| `sync/plan.py` | Compares the vault with Anki and shows the plan |
| `sync/apply.py` | Carries out the plan |

AnkiConnect can't delete a single card. So the script moves cards that you deleted to a temporary deck and deletes that deck, after checking that it holds nothing else.

The tests use a temporary vault and a simulated Anki, never your own:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt
pytest
```

## Licence

MIT, see [LICENSE](LICENSE).
