"""Perception: face + voice fusion -> MASTER_DETECTED event.

Design (all on-device, embeddings never leave the machine):
  camera frames -> RetinaFace+ArcFace -> FAISS vs enrolled embedding
  mic audio     -> ECAPA / Eagle voiceprint vs enrolled voiceprint
  both pass within FUSION_WINDOW seconds -> master_detected

Until you run enrollment (TODO file: enroll.py), a keyboard wake is used:
  --no-camera mode: press SPACE to emulate master_detected.

Status flags are written to /tmp/dante_hud.json so the HUD can show
the LIVE camera indicator and Ler_NOTICE pulse.
"""

from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path

from .state import load_config

PROFILE_DIR = Path(os.path.expanduser(
    os.environ.get("DANTE_PROFILE_DIR", "~/.dante/profiles")))
HUD_FLAG = Path("/tmp/dante_hud.json")


def hud_update(**flags):
    """Write tiny HUD flags (LIVE marker, notice pulse, mode)."""
    try:
        data = json.loads(HUD_FLAG.read_text()) if HUD_FLAG.exists() else {}
        data.update(flags)
        HUD_FLAG.write_text(json.dumps(data))
    except Exception:
        pass  # HUD absent — never crash perception


_face_app = None   # lazy InsightFace singleton — model load is slow (~3s)


def _get_face_app():
    global _face_app
    if _face_app is None:
        from insightface.app import FaceAnalysis
        _face_app = FaceAnalysis(name="buffalo_l",
                                 providers=["CPUExecutionProvider"])
        _face_app.prepare(ctx_id=0, det_size=(640, 640))
    return _face_app


_cap = None       # persistent camera handle — re-opening per poll is too slow
_cap_lock = threading.Lock()   # watch (2 Hz) + gestures (15 Hz) share _cap;
                               # concurrent read() on one handle tears frames


def _grab_frame():
    import cv2
    global _cap
    with _cap_lock:
        if _cap is None:
            _cap = cv2.VideoCapture(0)
        if not _cap.isOpened():
            return None
        ok, frame = _cap.read()
        return frame if ok else None


def face_match(threshold: float) -> bool:
    """Live camera frame -> InsightFace embedding -> cosine sim vs enrolled."""
    import numpy as np
    emb_file = PROFILE_DIR / "face.npy"
    if not emb_file.exists():
        return False  # not enrolled yet — never triggers
    frame = _grab_frame()
    if frame is None:
        return False  # camera absent/denied — fail quiet, never crash
    try:
        faces = _get_face_app().get(frame)
        if not faces:
            return False
        face = max(faces, key=lambda f: (f.bbox[2] - f.bbox[0]) * (f.bbox[3] - f.bbox[1]))
        live = face.normed_embedding
        stored = np.load(emb_file)
        return float(np.dot(live, stored)) >= threshold
    except Exception:
        return False  # model hiccup — never crash the watcher


def voice_match(threshold: float) -> bool:
    """TODO(enroll): ECAPA-TDNN/SpeechBrain (or Picovoice Eagle) voiceprint.

    Enrolled voiceprint lives at ~/.dante/profiles/voiceprint.npz
    """
    vp_file = PROFILE_DIR / "voiceprint.npz"
    if not vp_file.exists():
        return False
    # import torch, speechbrain  # or pveagle
    return False


def watch(state, poll_hz: int = 2, no_camera: bool = False):
    """Main perception loop. In --no-camera mode: SPACE triggers detection."""
    cfg = load_config()["perception"]
    face_t = cfg["face_match_threshold"]
    voice_t = cfg["voice_match_threshold"]
    window = cfg["fusion_window_seconds"]
    # voice_match is still a TODO stub (always False) — until a voiceprint is
    # enrolled, fuse on face alone; otherwise abs(now-0) > window forever
    has_voiceprint = (PROFILE_DIR / "voiceprint.npz").exists()

    face_seen_at = voice_seen_at = 0.0
    print("[dante.perception] watching… (enroll first for auto-detect)")

    while True:
        now = time.time()
        if face_match(face_t):
            face_seen_at = now
            hud_update(live=True)
        if has_voiceprint and voice_match(voice_t):
            voice_seen_at = now
        # decay — a match older than the window stops counting (also lets
        # MASTER_LEFT fire: face_seen_at previously never reset to 0)
        if face_seen_at and now - face_seen_at > window:
            face_seen_at = 0.0
            hud_update(live=False)
        if voice_seen_at and now - voice_seen_at > window:
            voice_seen_at = 0.0

        if has_voiceprint:
            fused = abs(face_seen_at - voice_seen_at) <= window and now - max(
                face_seen_at, voice_seen_at) < 5
        else:
            fused = face_seen_at > 0   # face-only until a voiceprint exists
        if fused and not state.master_present:
            state.master_present = True
            yield "MASTER_DETECTED"
        elif not face_seen_at and not voice_seen_at and state.master_present:
            state.master_present = False
            yield "MASTER_LEFT"

        if no_camera:
            try:
                import select
                r, _, _ = select.select([sys.stdin], [], [], 1 / poll_hz)
                if r and sys.stdin.readline().strip() == "":  # Enter pressed
                    state.master_present = True
                    yield "MASTER_DETECTED"
            except Exception:
                time.sleep(1 / poll_hz)
        else:
            time.sleep(1 / poll_hz)


import sys  # noqa: E402  (kept at bottom for the select.stdin usage)
