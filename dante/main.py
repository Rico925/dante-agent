"""Dante Agent — entry point / orchestrator.

    python -m dante.main            # normal boot (camera if enrolled)
    python -m dante.main --no-camera   # keyboard wake: press Enter
    python -m dante.main --quiet    # no arrival DT (quick-nudge mode)

Loop:
  perception -> MASTER_DETECTED -> Devil Trigger sequence -> listen/STT
  -> brain (OpenRouter) -> [tool calls via dispatch] -> Fish TTS out
"""

import argparse
import subprocess
import sys
import tempfile

from . import devil_trigger, mcp_tools, stt, tts
from .brain import ask
from .state import AgentState, load_config


def _handle_tool_calls(message, tool_calls):
    """Standard OpenAI tool loop: run each call, feed results back."""
    import json
    for call in tool_calls:
        name = call.function.name
        args = json.loads(call.function.arguments or "{}")
        result = mcp_tools.dispatch(name, args)
        message.tool_results = getattr(message, "tool_results", [])
        message.tool_results.append({"name": name, "result": result})
    return message


def converse(state: AgentState):
    """One listen-think-speak cycle. Returns False to exit."""
    try:
        text = stt.listen(seconds=6)
    except Exception as e:
        # mic denied / faster-whisper missing — say so, never kill the loop
        print(f"[dante] STT unavailable ({e.__class__.__name__}: {e})")
        return True
    if not text:
        return True
    if text.lower().strip() in {"quit", "goodbye", "jackpot out"}:
        tts.speak("(smirking) Catch you later.")
        return False
    if "jackpot" in text.lower():        # manual Devil Trigger summon
        devil_trigger.fire(state, first_of_day=False)
        return True

    state.push("user", text)
    full_reply = ""
    tools = mcp_tools.schemas()
    for chunk in ask(state, text, tools=tools, stream=True):
        full_reply += chunk
        print(f"[dante] {chunk}", end="", flush=True)
    print()
    state.push("assistant", full_reply)
    tts.speak(full_reply)
    return True


def _greet(keyless: bool = False):
    """Boot line. Never fatal — if Fish has no key yet, print instead."""
    try:
        tts.speak("(chuckle) Systems online. Let's rock.")
    except Exception as e:
        print(f"[dante] TTS unavailable ({e}) — silent boot")


def main():
    ap = argparse.ArgumentParser(description="Dante — Devil May Cry AI agent")
    ap.add_argument("--no-camera", action="store_true",
                    help="wake by pressing Enter (no perception stack)")
    ap.add_argument("--quiet", action="store_true",
                    help="skip the Devil Trigger arrival")
    args = ap.parse_args()

    state = AgentState(load_config())
    print("[dante] Systems online. Watching…")
    _greet()

    from .perception import watch
    from . import gestures
    if not args.no_camera:
        try:
            gestures.start()               # best-effort: no model -> quiet off
        except Exception as e:
            print(f"[dante] gestures unavailable ({e.__class__.__name__})")
    for event in watch(state, no_camera=args.no_camera):
        if event == "MASTER_DETECTED":
            first = state.should_fire_dt_today()
            if not args.quiet:
                devil_trigger.fire(state, first_of_day=first)
            state.mark_dt_fired()
            alive = True
            while alive:
                if gestures.take_pending() == "Victory":
                    devil_trigger.fire(state, first_of_day=False)
                alive = converse(state)
            state.master_present = False
            print("[dante] Master left. Back to idle.")


if __name__ == "__main__":
    main()
