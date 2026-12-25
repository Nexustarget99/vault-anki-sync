"""Reads config.toml and derives all settings from it."""

import os
import re
import sys
import tomllib
from pathlib import Path


class SyncError(Exception):
    """A problem the user can fix. Shown without a traceback."""


# config.toml is next to vault_anki_sync.py. The tests name another file, so they never read yours.
CONFIG_FILE = Path(os.environ.get("VAULT_ANKI_CONFIG") or Path(__file__).resolve().parent.parent / "config.toml")


def load_config(path):
    """Read config.toml and check it, so that a typo stops the script instead of being ignored."""
    try:
        with open(path, "rb") as f:
            given = tomllib.load(f)
    except FileNotFoundError:
        raise SyncError(f"{path} is missing. Copy config.example.toml, name the copy config.toml "
                        "and fill in your values.") from None
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as e:
        raise SyncError(f"Can't read {path}: {e}") from None

    config = {"vault": "", "name": "Vault", "excluded": [], "max_cards": 10} | given
    if unknown := set(given) - {"vault", "name", "excluded", "max_cards"}:
        raise SyncError(f"config.toml has an unknown setting: {', '.join(sorted(unknown))}. "
                        "Compare it with config.example.toml.")
    if not isinstance(config["vault"], str) or not config["vault"].strip():
        raise SyncError('config.toml needs the path of your vault, such as vault = "~/Documents/My Vault".')
    if not isinstance(config["name"], str) or not re.fullmatch(r"[^\W_]([^\W_]|[ -])*", config["name"]):
        raise SyncError('In config.toml, "name" may only have letters, digits, spaces and hyphens.')
    if not isinstance(config["excluded"], list) or not all(isinstance(e, str) and e for e in config["excluded"]):
        raise SyncError('In config.toml, "excluded" must be a list of folders, such as ["Templates", "Private"].')
    if type(config["max_cards"]) is not int or config["max_cards"] < 1:
        raise SyncError('In config.toml, "max_cards" must be a whole number, 1 or higher.')
    return config


try:
    CONFIG = load_config(CONFIG_FILE)
except SyncError as e:
    print(f"\nStopped: {e}")
    if "--pause" in sys.argv:
        input("\nPress Enter to close.")
    sys.exit(1)

VAULT = Path(CONFIG["vault"]).expanduser()
EXCLUDED = CONFIG["excluded"]
MAX_CARDS = CONFIG["max_cards"]
SLOTS = range(1, MAX_CARDS + 1)  # the card numbers a note can use

# Everything the script creates in Anki is named after the "name" setting.
NAME = CONFIG["name"]
SLUG = NAME.lower().replace(" ", "-")  # for tags and file names, which can't have spaces
ROOT_DECK = NAME
MODEL = f"{NAME} Note"
TRASH_DECK = f"{NAME} Sync Trash"  # exists only for a moment, while blank cards are deleted

SKIP_TAG = "unfinished"
