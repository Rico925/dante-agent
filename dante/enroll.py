"""Face enrollment — teach Dante who the master is. One-time, ~30 seconds.

    python -m dante.enroll

What it does:
  1. Opens your webcam (macOS will ask for camera permission once — Allow it)
  2. Detects your face with InsightFace (RetinaFace detection + ArcFace embedding)
  3. Averages 15 clean frames of your face into one embedding
  4. Saves it to ~/.dante/profiles/face.npy

From then on, dante.perception compares live camera faces against this
embedding -> MASTER_DETECTED -> the HUD knows it's really you.

Tips: good light, face the camera, no sunglasses.
"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

import numpy as np

PROFILE_DIR = Path(os.path.expanduser(
    os.environ.get("DANTE_PROFILE_DIR", "~/.dante/profiles")))


def main(samples: int = 15) -> str:
    import cv2
    from insightface.app import FaceAnalysis

    print("[enroll] loading InsightFace (first run downloads ~300MB, be patient)…")
    app = FaceAnalysis(name="buffalo_l",
                       providers=["CPUExecutionProvider"])
    app.prepare(ctx_id=0, det_size=(640, 640))

    cap = cv2.VideoCapture(0)
    if not cap.isOpened():
        return "ERROR: no camera — check macOS camera permissions"

    print(f"[enroll] camera open. Look at the lens — collecting {samples} clean frames…")
    embs = []
    grabs = 0
    while grabs < samples:
        ok, frame = cap.read()
        if not ok:
            continue
        faces = app.get(frame)
        if not faces:
            time.sleep(0.2)
            continue
        # largest face = the one closest to the camera (you, not a photo in the room)
        face = max(faces, key=lambda f: (f.bbox[2] - f.bbox[0]) * (f.bbox[3] - f.bbox[1]))
        embs.append(face.normed_embedding)
        grabs += 1
        print(f"[enroll] frame {grabs}/{samples}")
        time.sleep(0.15)                       # slight spread = more stable embedding

    cap.release()

    if len(embs) < 5:
        return f"ERROR: only got {len(embs)} usable frames — better light, try again"

    emb = np.mean(embs, axis=0)
    emb = emb / np.linalg.norm(emb)            # renormalize the mean

    PROFILE_DIR.mkdir(parents=True, exist_ok=True)
    out = PROFILE_DIR / "face.npy"
    np.save(out, emb)
    os.chmod(PROFILE_DIR, 0o700)
    return (f"ENROLLED — {len(embs)} frames averaged -> {out} "
            f"(dim {emb.shape[0]}). Dante can now recognize you.")


if __name__ == "__main__":
    extra = int(sys.argv[1]) if len(sys.argv) > 1 else 15
    print(main(extra))
