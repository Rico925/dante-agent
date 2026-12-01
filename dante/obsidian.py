"""Obsidian vault sync — Dante's brain, browsable.

Vault: ~/DanteVault (override: DANTE_VAULT env)
  Dante/Master's File.md    who the master is — Obsidian is SOURCE OF TRUTH:
                            edit it there, Dante reads it every turn
  Dante/Conversation Log.md  every chat turn, appended live with timestamps
                            (same rows as memory/memory.db)

Design: best-effort never-crash — the vault is a mirror, not the engine.
"""

from __future__ import annotations

import datetime
import os
from pathlib import Path

VAULT = Path(os.environ.get("DANTE_VAULT", "~/DanteVault")).expanduser()
MASTER = VAULT / "Master's File.md"
LOG = VAULT / "Conversation Log.md"


def read_master() -> str:
    """Master's file from the vault if present (Obsidian-edited), else None."""
    try:
        if MASTER.exists():
            return MASTER.read_text()
    except Exception:
        pass
    return None


def write_master(content: str):
    try:
        VAULT.mkdir(parents=True, exist_ok=True)
        MASTER.write_text(content)
    except Exception:
        pass


def append_turn(role: str, content: str):
    """Append one chat turn to the vault log with a timestamp."""
    try:
        VAULT.mkdir(parents=True, exist_ok=True)
        if not LOG.exists():
            LOG.write_text("# Dante — Conversation Log\n\n")
        ts = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
        with LOG.open("a") as f:
            f.write(f"\n## {ts} — {role}\n\n{content}\n")
    except Exception:
        pass


def seed_if_missing(history: list):
    """First run: put existing memory + master file into the vault."""
    try:
        if LOG.exists():
            return False
        VAULT.mkdir(parents=True, exist_ok=True)
        LOG.write_text("# Dante — Conversation Log (imported from agent memory)\n")
        for t in history:
            append_turn(t["role"], t["content"])
        return True
    except Exception:
        return False


def seed_master_if_missing(fallback_path: Path):
    try:
        if not MASTER.exists() and fallback_path.exists():
            write_master(fallback_path.read_text())
    except Exception:
        pass
