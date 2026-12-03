"""Hand gestures — on-device MediaPipe GestureRecognizer, camera-shared.

Mapping (canned labels the model actually emits):
  Open_Palm -> stop talking (kills current TTS playback) — "talk to the hand"
  Victory   -> queue Devil Trigger (main fires it at the next cycle)
  fist / thumb up / down / pointing / i love you -> HUD badge only

Runs in one background thread, sharing perception's camera handle.
Best-effort like everything else: model downloads once to ~/.dante/models/,
and any failure (offline, no camera, permission denied) disables gestures
quietly — never crashes the app.
"""

from __future__ import annotations

import json
import os
import threading
import time
import urllib.request
from pathlib import Path

from . import perception

MODEL = Path(os.path.expanduser("~/.dante/models/gesture_recognizer.task"))
MODEL_URL = ("https://storage.googleapis.com/mediapipe-models/"
             "gesture_recognizer/gesture_recognizer/float16/latest/"
             "gesture_recognizer.task")
COOLDOWN_S = 2.0        # per-label refire gate — stops flicker spam
FRAME_HZ = 15           # recognition rate; face_match only polls at 2 Hz

_pending: list[str] = []
_last_fire: dict[str, float] = {}
_lock = threading.Lock()


def take_pending() -> str | None:
    """Consume a queued high-value gesture (Victory -> Devil Trigger)."""
    with _lock:
        return _pending.pop(0) if _pending else None


def _gate(label: str) -> bool:
    """True when `label` may fire; enforces the per-label cooldown."""
    now = time.time()
    with _lock:
        if now - _last_fire.get(label, 0.0) < COOLDOWN_S:
            return False
        _last_fire[label] = now
        return True


def _badge(label: str):
    """Surface the gesture on the HUD (hud/index.html reads this field)."""
    try:
        data = json.loads(perception.HUD_FLAG.read_text()) \
            if perception.HUD_FLAG.exists() else {}
        data.update(gesture=label, gesture_at=time.time())
        perception.HUD_FLAG.write_text(json.dumps(data))
    except Exception:
        pass  # HUD absent — badge is cosmetic, never fatal


def _act(label: str):
    if not _gate(label):
        return
    _badge(label)
    if label == "Open_Palm":
        from . import tts
        tts.stop()                      # literal talk-to-the-hand interrupt
    elif label == "Victory":
        with _lock:
            _pending.append(label)


def _ensure_model() -> bool:
    if MODEL.exists() and MODEL.stat().st_size > 1000:
        return True
    try:
        MODEL.parent.mkdir(parents=True, exist_ok=True)
        tmp = MODEL.with_suffix(".part")
        urllib.request.urlretrieve(MODEL_URL, str(tmp))
        tmp.rename(MODEL)
        print(f"[dante.gestures] model downloaded -> {MODEL}")
        return True
    except Exception as e:
        print(f"[dante.gestures] no model ({e.__class__.__name__}) — "
              "gestures off")
        return False


def _loop():
    import cv2
    import mediapipe as mp
    from mediapipe.tasks import python as mp_python
    from mediapipe.tasks.python import vision

    base = mp_python.BaseOptions(model_asset_path=str(MODEL))
    opts = vision.GestureRecognizerOptions(
        base_options=base,
        running_mode=vision.RunningMode.VIDEO,
        num_hands=1,
        min_hand_detection_confidence=0.5)
    with vision.GestureRecognizer.create_from_options(opts) as recog:
        ts, misses = 0, 0
        while True:
            frame = perception._grab_frame()   # shared handle, never re-open
            if frame is None:
                time.sleep(0.2)
                continue
            img = mp.Image(image_format=mp.ImageFormat.SRGB,
                           data=cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
            ts += 66
            try:
                res = recog.recognize_for_video(img, ts)
                misses = 0
            except Exception:
                misses += 1
                if misses > 60:                # camera/model gone — retire
                    return
                time.sleep(0.2)
                continue
            if res.gestures and res.gestures[0]:
                top = res.gestures[0][0]
                if top.score >= 0.6 and top.category_name not in ("None", ""):
                    _act(top.category_name)
            time.sleep(1 / FRAME_HZ)


def start() -> bool:
    """Spawn the recognizer thread. False = gestures off (degrades quiet)."""
    if not _ensure_model():
        return False
    threading.Thread(target=_loop, daemon=True,
                     name="dante-gestures").start()
    print("[dante.gestures] hands live — ✋ palm = stop, ✌ = Devil Trigger")
    return True
