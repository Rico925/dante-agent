"""KEYLESS SMOKE TEST — proves the full Dante loop works without any API keys.

Paid providers (brain + TTS) are stubbed with canned outputs; everything else
(routing, state machine, DT sequence, MCP dispatch, HUD flags) runs for real.

Run:
    source .venv/bin/activate && python tests_smoke.py
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

DANTE_LINES = [
    "(chuckling) Well, well… look who's back. Miss me?",
    "(smirking) Got it. Next time make it a challenge.",
]

# ---- 0. imports + config ----------------------------------------------------
from dante import brain, devil_trigger, mcp_tools, perception, state as dstate, tts
from dante.state import AgentState, load_config, load_persona

cfg = load_config()
assert len(load_persona()) > 1000, "persona missing"
print("[0] imports + config + persona ................ OK")

# ---- 1. tool schemas are OpenAI-valid ---------------------------------------
for t in mcp_tools.schemas():
    fn = t["function"]
    assert set(t) == {"type", "function"} and fn["name"] and "parameters" in fn
print(f"[1] {len(mcp_tools.TOOL_SCHEMAS)} OpenAI-valid tool schemas ....... OK")

# ---- 2. state machine -------------------------------------------------------
st = AgentState(cfg)
assert st.should_fire_dt_today() is True          # first boot -> DT allowed
st.mark_dt_fired()
assert st.should_fire_dt_today() is False         # second time -> suppressed
st.devil_trigger = True
print("[2] DT once-per-day bookkeeping .................. OK")

# ---- 3. brain fails LOUDLY but cleanly with no key --------------------------
# temporarily hide every brain key so this checks the keyless path even on a
# machine whose .env already has one (NVIDIA/GEMINI/OPENROUTER + backups)
import os
_KEY_VARS = [k for k in os.environ
             if k.endswith("_API_KEY") and k != "FISH_API_KEY"]
_saved = {k: os.environ.pop(k) for k in _KEY_VARS}
if "DANTE_BRAIN_PROVIDER" in os.environ:
    _saved["DANTE_BRAIN_PROVIDER"] = os.environ.pop("DANTE_BRAIN_PROVIDER")
try:
    next(brain.ask(st, "hi"))
    raise AssertionError("brain should raise without any brain API key")
except brain.MissingKeyError:
    pass
finally:
    os.environ.update(_saved)
st.devil_trigger = False
print("[3] missing-key error surfaces cleanly ........... OK")

# ---- 4. MCP dispatch: every tool returns JSON, no crash ---------------------
NEW_ARSENAL = ["calendar_list_events", "gmail_search_threads",
               "perplexity_search", "playwright_browse",
               "whatsapp_list_recent_chats", "whatsapp_search_messages",
               "whatsapp_send_message", "revenue_overview",
               "meetings_list_upcoming"]
for name in NEW_ARSENAL:
    out = json.loads(mcp_tools.dispatch(name, {"query": "test", "url": "https://x",
                                               "date": None, "recipient": "1",
                                               "message": "m"}))
    assert "error" in out or "HELD" in str(out), f"{name} -> {out}"
# Royalguard must HOLD sends before explicit approval
held = json.loads(mcp_tools.dispatch("whatsapp_send_message",
                                     {"recipient": "+123", "message": "hi"}))
assert held["status"] == "HELD", held
print(f"[4] {len(NEW_ARSENAL)} tools dispatch -> structured errors … OK (Royalguard holds sends)")

# ---- 4b. ROSTER: MS-taxonomy subagents route the right way -------------------
from dante import roster
assert roster.is_roster_name("lady") and roster.is_roster_name("Nightmare")
hits = {
    "research the latest on AI chips": "Trickster",
    "analyze my last 20 payments": "Shadow",
    "open the site and fill the form": "Gunslinger",
    "when is my next meeting": "Griffon",
    "how much revenue did we do": "Lady",
    "plan my weekend": "Patty",
    "what should I eat tonight, pizza?": "Patty",
    "got any fun ideas for my free evening": "Patty",
    "analyze receipts then send it": "any",          # first-match is fine
}
for text, expected in hits.items():
    agent = roster.dispatch_style(text)
    assert agent is not None, f"no subagent for: {text}"
    if expected != "any":
        assert agent.name == expected, f"{text!r} -> {agent.name}, want {expected}"
critic = roster.dispatch_style("delete everything in the folder")
assert critic and critic.name == "Royalguard", "critic must gate destructive asks"
assert "Shadow" in roster.roster_brief(True)
print(f"[4b] roster: {len(roster.ROSTER)} subagents, natural-language routing OK")

# ---- 5. THE FULL LOOP with stubbed providers --------------------------------
spoken = []
tts.speak = lambda text: spoken.append(text)                     # stub TTS
devil_trigger._sting = lambda: None                              # no audio file yet
def fake_ask(_state, _msg, tools=None, stream=True):
    yield DANTE_LINES[len(spoken) % len(DANTE_LINES)]
dstate_mod = sys.modules["dante.devil_trigger"]
_saved_ask = dstate_mod.ask
dstate_mod.ask = fake_ask                                        # stub brain

hud_before = perception.HUD_FLAG.read_text() if perception.HUD_FLAG.exists() else "{}"
task = devil_trigger.fire(st, first_of_day=True)
dstate_mod.ask = _saved_ask

assert task == "briefing", task                                  # first-of-day task
assert spoken, "Dante said nothing!"
assert spoken[0] in devil_trigger.QUIPS, spoken[0]               # a quip came out
assert any("Got it" in s for s in spoken[1:]), spoken            # briefing narrated
hud_after = json.loads(perception.HUD_FLAG.read_text()) if perception.HUD_FLAG.exists() else {}
print(f"[5] FULL DT ARRIVAL LOOP .......................... OK")
print(f"    task fired: {task}")
for s in spoken:
    print(f"    spoken: {s}")
print(f"    HUD flags  : {json.dumps(hud_after)[:90]}…")

print("\n=== SMOKE TEST GREEN — machinery works; keys only unlock voice+brain ===")
