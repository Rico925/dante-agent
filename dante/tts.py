"""Dante's voice — tiered TTS chain, never crashes:

  1. fish     Fish Audio Dante voice clone (the REAL Dante voice)
              uses s2.1-pro + reference_id; needs FISH_API_KEY + account credit
  2. edge     Microsoft Edge TTS  en-US-GuyNeural, pitch-down for Dante
              FREE, no key, needs network. pip install edge-tts (already in venv)
  3. macsay   macOS built-in `say` -> WAVE. FREE, works fully offline.

generate_bytes(text) -> (bytes, mime, provider_label) — always resolves.
generate() -> (bytes, mime, provider_label) same thing, public name.
speak(text) -> plays locally (CLI), returns path.
"""

from __future__ import annotations

import os
import sys
import tempfile
import subprocess
from pathlib import Path

import requests
from dotenv import load_dotenv

from .state import ROOT, load_config

load_dotenv(str(Path(ROOT) / ".env") if (Path(ROOT) / ".env").exists() else None)

API_URL = "https://api.fish.audio/v1/tts"

EDGE_VOICE = "en-US-GuyNeural"   # cocky-ish, punchy — closest free Dante energy

# deep male macOS voices to try, in order (fall back to default voice)
MAC_SAY_VOICES = ["Reed", "Fred", "Ralph"]


def _active_reference_id(cfg: dict, vergil: bool = False) -> str:
    if vergil:
        ids = cfg["voice"].get("vergil_reference_ids") or {}
        if ids:
            return ids.get(cfg["voice"].get("active_vergil", "vergil"),
                           next(iter(ids.values())))
    env_override = os.environ.get("FISH_DANTE_VOICE_ID")
    if env_override:
        return env_override
    voice_cfg = cfg["voice"]
    return voice_cfg["dante_reference_ids"][voice_cfg["active"]]


def _fish_bytes(text: str, cfg: dict, vergil: bool = False) -> tuple[bytes, str, str]:
    resp = requests.post(
        API_URL,
        headers={
            "Authorization": f"Bearer {os.environ['FISH_API_KEY']}",
            "Content-Type": "application/json",
            "model": cfg["voice"]["model"],
        },
        json={"text": text, "reference_id": _active_reference_id(cfg, vergil),
              "format": "mp3"},
        timeout=60,
    )
    resp.raise_for_status()
    return resp.content, "audio/mpeg", "fish-vergil" if vergil else "fish-dante"


def _edge_bytes(text: str) -> tuple[bytes, str, str]:
    import asyncio
    import edge_tts

    async def _gen():
        comm = edge_tts.Communicate(text, voice=EDGE_VOICE,
                                    rate="+6%", pitch="-4Hz")
        chunks = []
        async for chunk in comm.stream():
            if chunk["type"] == "audio":
                chunks.append(chunk["data"])
        return b"".join(chunks)

    data = asyncio.run(_gen())
    if not data:
        raise RuntimeError("edge-tts returned no audio")
    return data, "audio/mpeg", "edge-tts"


def _macsay_bytes(text: str) -> tuple[bytes, str, str]:
    out = Path(tempfile.gettempdir()) / "dante_macsay.wav"
    voice = None
    installed = subprocess.run(["say", "-v", "?"], capture_output=True,
                               text=True).stdout
    for cand in MAC_SAY_VOICES:
        if any(line.startswith(cand + " ") for line in installed.splitlines()):
            voice = cand
            break
    cmd = ["say", "-o", str(out), "--file-format=WAVE",
           "--data-format=LEI16@22050"]
    if voice:
        cmd += ["-v", voice]
    cmd.append(text[:800])
    subprocess.run(cmd, check=True)
    return out.read_bytes(), "audio/wav", f"macos-say{'-'+voice if voice else ''}"


def _fallbacks(text: str, cfg: dict, vergil: bool = False):
    if os.environ.get("FISH_API_KEY"):
        yield ("fish", lambda: _fish_bytes(text, cfg, vergil))
    try:
        import edge_tts  # noqa: F401
        yield ("edge-tts", lambda: _edge_bytes(text))
    except ImportError:
        pass
    yield ("macos-say", lambda: _macsay_bytes(text))


def generate(text: str, vergil: bool = False) -> tuple[bytes, str, str]:
    """Speak 'text' through the best available voice. Never raises."""
    cfg = load_config()
    errors = []
    for name, fn in _fallbacks(text, cfg, vergil):
        try:
            data, mime, label = fn()
            if data:
                return data, mime, label
        except Exception as e:
            errors.append(f"{name}: {e.__class__.__name__}")
    raise RuntimeError("no TTS voice available — errors: " + "; ".join(errors))


# backward-compatible alias used by dante.server
generate_bytes = generate


_playing = None   # live afplay/ffplay handle — stop() kills it (palm gesture)


def play(path: str):
    global _playing
    cmd = (["afplay", str(path)] if sys.platform == "darwin" else
           ["ffplay", "-nodisp", "-autoexit", "-loglevel", "quiet", str(path)])
    _playing = subprocess.Popen(cmd)
    try:
        _playing.wait()
    except KeyboardInterrupt:
        pass
    finally:
        _playing = None


def stop():
    """Kill current playback mid-line (hand-palm interrupt). Never raises."""
    global _playing
    try:
        if _playing is not None and _playing.poll() is None:
            _playing.terminate()
    except Exception:
        pass


def speak(text: str) -> str:
    data, mime, provider = generate(text)
    ext = "mp3" if mime == "audio/mpeg" else "wav"
    out = Path(tempfile.gettempdir()) / f"dante_line.{ext}"
    out.write_bytes(data)
    print(f"[dante.tts] voice: {provider}")
    play(str(out))
    return str(out)


if __name__ == "__main__":
    line = " ".join(sys.argv[1:]) or "Let's rock, baby."
    print(f"[dante.tts] {line}")
    speak(line)
