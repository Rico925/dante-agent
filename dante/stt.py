"""Local speech-to-text via faster-whisper (no cloud for your words).

Standalone test:
    python -m dante.stt --mic
"""

from __future__ import annotations

import os
import sys
import time
import subprocess
import wave


def transcribe_wav(path: str, model_size: str = "small") -> str:
    from faster_whisper import WhisperModel

    model = WhisperModel(model_size, device="auto", compute_type="auto")
    segments, _info = model.transcribe(path, vad_filter=True)
    return " ".join(s.text.strip() for s in segments).strip()


def record_to_wav(seconds: int = 6, out: str = "/tmp/dante_mic.wav", rate: int = 16000) -> str:
    """macOS fallback: record via `sox`/`rec`, else sounddevice."""
    if subprocess.call(["which", "rec"], stdout=subprocess.DEVNULL) == 0:
        subprocess.run(["rec", "-r", str(rate), "-c", "1", out, "trim", "0", str(seconds)], check=True)
        return out

    import numpy as np
    import sounddevice as sd

    print(f"[dante.stt] recording {seconds}s…")
    frames = sd.rec(int(seconds * rate), samplerate=rate, channels=1, dtype="int16")
    sd.wait()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(frames.tobytes())
    return out


def listen(seconds: int = 6) -> str:
    """Record -> transcribe. Called by main loop."""
    wav = record_to_wav(seconds=seconds)
    return transcribe_wav(wav)


if __name__ == "__main__":
    secs = int(sys.argv[sys.argv.index("--mic") + 1]) if "--mic" in sys.argv and len(sys.argv) > sys.argv.index("--mic") + 1 else 6
    print(listen(secs))
