"""GESTURE SELF-CHECK — classification-free logic: cooldown, dispatch, queue.

Run:
    source .venv/bin/activate && python tests_gestures.py
"""
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from dante import gestures

# 1. cooldown gate: fires once per window, then blocks, then re-arms
assert gestures._gate("Open_Palm") is True, "first fire must pass"
assert gestures._gate("Open_Palm") is False, "cooldown not enforced"
assert gestures._gate("Victory") is True, "cooldown must be per-label"
gestures._last_fire["Open_Palm"] = time.time() - gestures.COOLDOWN_S - 1
assert gestures._gate("Open_Palm") is True, "gate did not re-arm"
print("[1] cooldown gate: fires, blocks, re-arms ............. OK")

# 2. dispatch: palm kills TTS (mocked), Victory queues, others badge-only
from dante import tts as _tts
gestures._last_fire.clear()               # test 1 left the cooldown armed
called = []
_orig_stop = _tts.stop
_tts.stop = lambda: called.append("stop")
try:
    gestures._act("Open_Palm")
    assert called == ["stop"], f"palm did not stop TTS: {called}"
    assert gestures.take_pending() is None, "palm must not queue DT"
    gestures._act("Victory")
    assert gestures.take_pending() == "Victory", "victory not queued"
    assert gestures.take_pending() is None, "queue must drain"
    # 3. other gestures: badge only, no side effects
    gestures._act("Closed_Fist")
    assert called == ["stop"], "fist must not touch TTS"
finally:
    _tts.stop = _orig_stop
hud = json.loads(gestures.perception.HUD_FLAG.read_text())
assert hud.get("gesture") == "Closed_Fist" and "gesture_at" in hud, hud
print("[2] dispatch: palm->stop, victory->queued, fist inert  OK")
print("[3] badge-only gestures write HUD flag ............... OK")

# 4. missing model -> start() False, no thread, no crash
orig = gestures.MODEL
gestures.MODEL = Path("/nonexistent/hand_gesture.task")
try:
    assert gestures.start() is False, "start must fail quiet without model"
finally:
    gestures.MODEL = orig
print("[4] no model -> quiet disable, no crash .............. OK")

print("\nGESTURE CHECKS GREEN — palm stop, victory DT, badge HUD.")
