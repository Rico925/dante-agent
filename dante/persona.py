"""System prompt loader (single source of truth: personas/dante_system_prompt.md)."""

from .state import load_persona

__all__ = ["load_persona"]
