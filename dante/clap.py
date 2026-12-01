"""Clap-to-wake: a sharp clap re-opens the Dante OS (HUD) — no Terminal.

Runs as a LaunchAgent (com.dante.whatsapp-style silent daemon). Listens to
the mic with sounddevice, tracks the ambient noise floor, and when a loud
broadband transient (a clap) spikes well above it, opens the HUD.

Calibration knobs (env):
  DANTE_CLAP_SENS   spike multiplier over ambient floor (default 6, lower = keener)
  DANTE_CLAP_FLOOR  absolute floor to ignore dead-quiet micro-claps (default 0.02)
  DANTE_CLAP_DEBOUNCE seconds between opens (default 4)

First run: macOS will ask for MICROPHONE permission — click Allow.
"""

from __future__ import annotations

import os
import subprocess
import time

import numpy as np

RATE = 16000
BLOCK = 1600  # 100 ms per block


def listen() -> None:
    import sounddevice as sd

    sens = float(os.environ.get("DANTE_CLAP_SENS", "6"))
    floor = float(os.environ.get("DANTE_CLAP_FLOOR", "0.02"))
    debounce = float(os.environ.get("DANTE_CLAP_DEBOUNCE", "4"))

    ambient: list[float] = []
    last_open = 0.0
    stream = sd.InputStream(samplerate=RATE, channels=1, dtype="float32",
                            blocksize=BLOCK)
    stream.start()
    print("[clap] listening — clap to open the Dante OS", flush=True)
    while True:
        audio, _ = stream.read(BLOCK)
        rms = float(np.sqrt(np.mean(audio ** 2)) + 1e-9)
        ambient.append(rms)
        if len(ambient) > 100:            # ~10 s rolling noise floor
            ambient.pop(0)
        base = float(np.mean(ambient))
        spike = rms > max(base * sens, floor)
        if spike and time.time() - last_open > debounce:
            last_open = time.time()
            print(f"[clap] CLAP detected (rms {rms:.3f} vs floor {base:.3f}) "
                  f"-> opening HUD", flush=True)
            subprocess.run(["open", "http://localhost:8765/hud/"])


if __name__ == "__main__":
    try:
        listen()
    except Exception as e:
        print(f"[clap] fatal: {e.__class__.__name__}: {e}", flush=True)
        time.sleep(3)                     # keepalive restarts us after a pause
        raise
