"""Devil Trigger arrival sequence.

MASTER_DETECTED -> DT state machine:
  1. sting  : assets/dt_sting.mp3 (2-3 s riff; needs a file you own)
  2. ignite : HUD flags — sigil spins up, palette white -> #910000 pulse
  3. quip   : Fish Audio Dante line, emotion-tagged
  4. gauge  : HUD 'meter' = token budget indicator (DT = heavy-brain mode)
  5. task   : fun-task roulette (briefing / intel_drop / style_rank / …)

Config: config.json -> arrivals
Flags written to /tmp/dante_hud.json for the HUD layer.
"""

import json
import random
import sys
import time
from pathlib import Path

from . import mcp_tools, tts
from .brain import ask
from .state import AgentState, ROOT, load_config

HUD_FLAG = Path("/tmp/dante_hud.json")

QUIPS = [
    "(chuckle) Well, well… look who's back.",
    "(smirking) Took you long enough. Board's been waiting.",
    "(chuckle) Clock's ticking. Guess we're both out of time.",
    "(faking a yawn) Finally. I was starting to get bored.",
]

FUN_TASKS = ["briefing", "intel_drop", "style_rank", "devils_encore",
             "shot_of_the_day"]


def _hud(**flags):
    try:
        data = json.loads(HUD_FLAG.read_text()) if HUD_FLAG.exists() else {}
        data.update(flags)
        HUD_FLAG.write_text(json.dumps(data))
    except Exception:
        pass


def _sting():
    """Play the local DT sting if present. Stay silent otherwise."""
    cfg = load_config()["assets"]["dt_sting"]
    path = ROOT / cfg
    if not path.exists():
        print("[devil_trigger] no sting file — drop assets/dt_sting.mp3",
              file=sys.stderr)
        return
    subprocess_play(str(path))


def subprocess_play(path: str, background: bool = True):
    import subprocess
    if sys.platform == "darwin":
        cmd = ["afplay", path]
        if background:
            subprocess.Popen(cmd)
        else:
            subprocess.run(cmd, check=False)
    # TODO: ffplay fallback for non-mac


def fire(state: AgentState, first_of_day: bool = True):
    """Run the full arrival sequence. Returns the fun-task name executed."""
    cfg = state.config["arrivals"]

    # 1-2: sting + ignite
    _hud(sigil="igniting", palette="dt", gauge_charge=71)
    _sting()
    time.sleep(2.5)

    # 3: quip
    tts.speak(random.choice(QUIPS))
    _hud(sigil="raw", palette="dt")

    # 4: DT gauge = token budget meter disguise
    _hud(gauge_charge=96, note="DT is the token-budget meter in disguise")

    # 5: fun task
    task = cfg["first_arrival_of_day"] if first_of_day else random.choice(FUN_TASKS)
    run_fun_task(state, task)

    _hud(sigil="idle", palette="white", gauge_charge=64)
    return task


def run_fun_task(state: AgentState, task: str):
    """Each fun task = one MCP-backed Dante narration."""
    if task == "briefing":
        # Calendar + mail + today's top stories — the MCP-backed mission read-out
        try:
            events = mcp_tools.dispatch("calendar_list_events", {})
            mail = mcp_tools.dispatch("gmail_search_threads", {"query": "is:unread"})
            news = mcp_tools.dispatch("news_now", {})
        except Exception:
            events = mail = news = '{"error": "calendar/gmail MCP not wired yet"}'
        try:
            heads = "; ".join(h["title"]
                              for h in json.loads(news).get("headlines", [])[:4])
        except Exception:
            heads = ""
        brief = (
            "Board check. "
            f"Calendar says: {events}. "
            f"Unread mail: {mail}. "
            + (f"Top stories: {heads}. " if heads else "")
            + "Anything else, or are we done here?"
        )
        _speak_dante(state, brief)

    elif task == "intel_drop":
        topics = ["your top project", "AI agent news", "your favourite team"]
        r = mcp_tools.dispatch("perplexity_search",
                               {"query": f"top news today about {random.choice(topics)}"})
        _speak_dante(state, f"Trick says you'll want to see this. {r}")

    elif task == "style_rank":
        _speak_dante(state, "(smirking) Style rank today: S. Don't make me "
                            "say it twice — go do something cool.")

    elif task == "devils_encore":
        _sting()
        _hud(sigil="raw", palette="dt", style="S")
        time.sleep(2)
        _hud(sigil="idle", palette="white")
        _speak_dante(state, "(chuckling) Encore. Jackpot.")

    elif task == "shot_of_the_day":
        track = "https://news.ycombinator.com"  # user-configurable later
        shot = mcp_tools.dispatch("playwright_browse", {"url": track})
        _speak_dante(state, f"Gunslinger took a look at {track}. {shot}")

    else:
        _speak_dante(state, "(shrug) Even I don't know what trick that was.")


def _speak_dante(state: AgentState, content: str):
    """Route through the brain so the line comes out IN PERSONA, then speak.
    If the brain is unavailable (missing key etc.), speak the raw content so
    the arrival never dies just because one provider is down."""
    dante_line = ""
    try:
        for chunk in ask(state, f"Say this to the user in your voice, 1-3 sentences: {content}"):
            dante_line += chunk
    except Exception as e:
        print(f"[devil_trigger] brain unavailable ({e.__class__.__name__}) — using raw line",
              file=sys.stderr)
        dante_line = content
    tts.speak(dante_line.strip() or content)
