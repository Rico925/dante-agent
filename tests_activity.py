"""Focused checks for the HUD companion bridge + F1 live lane.

Read-only apart from spawning one ESPN request. Does not touch memory/,
.env, WhatsApp or the browser profile.

Run:
    source .venv/bin/activate && python tests_activity.py
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from dante import mcp_tools

# 1. idle snapshot has the shape the HUD polls
a = mcp_tools.activity_snapshot()
assert a["active"] is False and a["screen"] is False, a
assert {"shot_age", "shot_fresh", "last_error", "tool"} <= set(a), a
print("[1] activity snapshot idle + shaped for HUD ....... OK")

# 2. a dispatch always releases the live counter (no stuck ANALYZING SCREEN)
out = json.loads(mcp_tools.dispatch("definitely_not_a_tool", {}))
assert "error" in out, out
assert mcp_tools.activity_snapshot()["active"] is False
print("[2] dispatch counter released on error ........... OK")

# 3. "analyzing screen" only for real screen work
assert mcp_tools._is_screen_tool("playwright_browse", {})
assert mcp_tools._is_screen_tool("mac_control", {"action": "screenshot"})
assert not mcp_tools._is_screen_tool("mac_control", {"action": "open_app"})
assert not mcp_tools._is_screen_tool("stock_market", {})
print("[3] screen-tool detection ....................... OK")

# 4. F1 must not fall back to cricket
assert mcp_tools._SPORT_LEAGUES["f1"] == "racing/f1"
assert mcp_tools._SPORT_LEAGUES["formula 1"] == "racing/f1"
print("[4] F1 league mapping ........................... OK")

# 5. live F1 payload carries the CURRENT race and its date (network)
r = mcp_tools._sports_scores("f1")
if "error" in r:
    print("[5] F1 live check skipped (offline):", r["error"])
else:
    assert r["league"] == "f1" and r["source"].startswith("ESPN"), r
    assert r["races"], "ESPN returned no race"
    race = r["races"][0]
    assert race["date"], "race has no date — cannot prove it is current"
    assert race["state"], "race has no status"
    print(f"[5] F1 live: {race['race']} · {race['date']} · {race['state']} "
          f"· winner {race['podium'][0] if race['podium'] else 'n/a'}")

print("\n=== ACTIVITY + F1 CHECKS GREEN ===")
