"""Prepares every test: a temporary vault and a simulated Anki."""

import os
from argparse import Namespace
from pathlib import Path

import pytest

# Must happen before anything from sync is imported, because the settings are read on import.
os.environ["VAULT_ANKI_CONFIG"] = str(Path(__file__).parent.parent / "config.example.toml")

import sync.anki  # noqa: E402
import vault_anki_sync  # noqa: E402
from fake_anki import FakeAnki, serve  # noqa: E402


@pytest.fixture
def anki(monkeypatch):
    """The simulated Anki. The script talks to it instead of the real one."""
    fake = FakeAnki()
    server = serve(fake)
    monkeypatch.setattr(sync.anki, "ANKI_URL", f"http://127.0.0.1:{server.server_port}")
    yield fake
    server.shutdown()
    server.server_close()


@pytest.fixture
def vault(tmp_path):
    """An empty Obsidian vault with one folder, IT."""
    (tmp_path / ".obsidian").mkdir()
    (tmp_path / "IT").mkdir()
    return tmp_path


@pytest.fixture
def sync_vault(vault, anki, monkeypatch, capsys):
    """Runs a sync, answers the question with y, and returns (success, printed text)."""
    monkeypatch.setattr("builtins.input", lambda *_: "y")

    def run(dry_run=False):
        success = vault_anki_sync.run(Namespace(vault=vault, dry_run=dry_run))
        return success, capsys.readouterr().out
    return run
