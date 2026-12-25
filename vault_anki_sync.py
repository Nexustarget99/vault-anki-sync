#!/usr/bin/env python3
"""Syncs the cards in an Obsidian vault to Anki.

    python3 vault_anki_sync.py              show the plan, ask, then sync
    python3 vault_anki_sync.py --dry-run    only show the plan
    python3 vault_anki_sync.py --install-launcher
                                            put an icon on the desktop and in the menu

One Obsidian note becomes one Anki note with up to max_cards cards. The vault is the
only source of truth: the script writes to Anki and never copies content back.
In the vault it only writes the Anki ID and the card numbers. It never runs Git.

Anki must be open, with the AnkiConnect add-on switched on.
Needs Python 3.11 or newer and no extra packages. See README.md for the rules.
Your settings are in config.toml, next to this script.
"""

import argparse
import subprocess
import sys
from pathlib import Path

from sync.anki import AnkiState, anki
from sync.apply import apply_plan
from sync.config import NAME, SLUG, VAULT, SyncError
from sync.plan import confirm, make_plan, show_plan

# --- Desktop launcher -------------------------------------------------------

def install_launcher():
    script = Path(__file__).resolve()
    entry = f"""[Desktop Entry]
Type=Application
Name={NAME} Anki Sync
Comment=Sync the cards in your Obsidian vault to Anki
Exec=python3 "{script}" --pause
Icon={script.parent / "assets" / "icon.svg"}
Terminal=true
Categories=Education;
"""
    try:
        desktop = subprocess.run(["xdg-user-dir", "DESKTOP"], capture_output=True, text=True).stdout.strip()
    except OSError:
        desktop = ""
    desktop = Path(desktop) if desktop else Path.home() / "Desktop"
    for folder in (desktop, Path.home() / ".local/share/applications"):
        folder.mkdir(parents=True, exist_ok=True)
        target = folder / f"{SLUG}-anki-sync.desktop"
        target.write_text(entry, encoding="utf-8")
        target.chmod(0o755)
        print(f"Created {target}")
    print("If you move the script later, run this again.")


# --- Start ------------------------------------------------------------------

def run(args):
    vault = args.vault.expanduser().resolve()
    print(f"Vault: {vault}")
    anki("version")
    state = AnkiState()
    plan = make_plan(vault, state)
    show_plan(plan, state)
    if not (plan.changes or plan.deletions or plan.emptied or state.design_changed):
        print("\nNothing to do.")
        return not plan.problems
    if args.dry_run:
        print("\nDry run, nothing was changed.")
        return not plan.problems
    if not confirm(plan):
        print("Nothing was changed.")
        return True
    return apply_plan(plan, state) and not plan.problems


def main():
    parser = argparse.ArgumentParser(description="Syncs the cards in an Obsidian vault to Anki.")
    parser.add_argument("--dry-run", action="store_true", help="only show the plan")
    parser.add_argument("--vault", type=Path, default=VAULT, help=f"vault folder (default: {VAULT})")
    parser.add_argument("--install-launcher", action="store_true", help="put an icon on the desktop and in the menu")
    parser.add_argument("--pause", action="store_true", help="wait for Enter at the end, for the launcher")
    args = parser.parse_args()
    code = 0
    try:
        if args.install_launcher:
            install_launcher()
        else:
            code = 0 if run(args) else 1
    except SyncError as e:
        print(f"\nStopped: {e}")
        code = 1
    except (KeyboardInterrupt, EOFError):
        print("\nStopped.")
        code = 1
    except Exception:  # keep the window open so the error can be read
        import traceback
        traceback.print_exc()
        print("\nThis is a bug in the script. Please report it on GitHub with the text above.")
        code = 1
    if args.pause:
        try:
            input("\nPress Enter to close.")
        except (KeyboardInterrupt, EOFError):
            pass
    sys.exit(code)


if __name__ == "__main__":
    main()
