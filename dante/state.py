"""Dante Agent — shared agent state."""
from __future__ import annotations

import json
import os
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def load_config() -> dict:
    with open(ROOT / "config.json") as f:
        return json.load(f)


def load_persona(vergil: bool = False) -> str:
    name = "vergil_system_prompt.md" if vergil else "dante_system_prompt.md"
    with open(ROOT / "personas" / name) as f:
        return f.read()


def now_line() -> str:
    """The one true clock — every brain path must include this."""
    import datetime
    return ("Today is "
            + datetime.datetime.now().strftime("%A, %B %d, %Y — %H:%M local time")
            + ". Trust THIS over any date in memory.")


class AgentState:
    """One shared object all modules read/write."""

    def __init__(self, config: dict):
        self.config = config
        self.devil_trigger = False          # OpenRouter brain engaged
        self.vergil = False                 # Vergil mode (blue theme + voice)
        self.master_present = False         # face+voice fusion confirmed
        self.dt_today: date | None = None   # last full DT sequence date
        self.history: list[dict] = []       # conversation turns
        self.mic_hot = False
        from .memory_store import MemoryStore
        self.memory = MemoryStore(ROOT / "memory" / "memory.db")
        self._load_history()                # survive restarts

    # ---- Devil Trigger bookkeeping ----
    def should_fire_dt_today(self) -> bool:
        cfg = self.config["perception"].get("dt_once_per_day", True)
        return cfg and self.dt_today != date.today()

    def mark_dt_fired(self):
        self.dt_today = date.today()

    def _load_history(self):
        """Restore conversation from the store (persistent memory)."""
        try:
            self.history = self.memory.recent(
                self.config["brain"]["max_history_turns"] * 2)
        except Exception:
            self.history = []           # broken store -> fresh memory, never crash

    def push(self, role: str, content: str):
        """Append a turn, trim the window, and write through to the store.

        One insert feeds both views: the recent window (brain context) and the
        permanent turn store (RAG) — same connected memory, no second file."""
        limit = self.config["brain"]["max_history_turns"]
        self.history.append({"role": role, "content": content})
        if len(self.history) > limit * 2:
            self.history = self.history[-limit * 2 :]
        try:
            self.memory.append(role, content)
        except Exception:
            pass                        # memory is best-effort, never block a reply
        try:
            from . import obsidian
            obsidian.append_turn(role, content)   # mirror to Obsidian vault
        except Exception:
            pass
