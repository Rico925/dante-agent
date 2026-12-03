"""Dante Agent — local server (stdlib only, no flask/fastapi needed).

    python -m dante.server        →  http://localhost:8765/hud/

What it serves:
  /hud/*                    the HUD (hud/index.html)
  POST /ask    {text}       THE PROCESSOR: persona system prompt + history +
                            12 tool schemas -> OpenRouter -> tool dispatch ->
                            second call to fuse results -> final Dante reply.
                            Devil Trigger (state.devil_trigger) swaps the model.
                            No key? falls back to demo reply, flagged as such.
  POST /speak   {text}      Fish Audio TTS with the Dante voice -> mp3 bytes.
                            Played by the HUD through <audio>.
  POST /dt      {"on":bool} flips Devil Trigger server-side (model swap)
  GET  /state               truth flags which keys are SET, enrollment counts
"""

from __future__ import annotations

import json
import re
import os
import threading
import time
import subprocess
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from dotenv import dotenv_values

from .brain import (_get_client, _route, MissingKeyError, active_provider,
                    next_provider, _extra_body)
from . import mcp_tools, roster, tts
from .state import AgentState, load_config, load_persona, now_line

ROOT = Path(__file__).resolve().parent.parent
ENV = dotenv_values(ROOT / ".env")
state = AgentState(load_config())


def keys_truth():
    def set(k):
        v = ENV.get(k) or os.environ.get(k)
        return bool(v and len(str(v)) > 8)
    brain = active_provider()
    return {
        "nvidia": set("NVIDIA_API_KEY"),
        "gemini": set("GEMINI_API_KEY"),
        "openrouter": set("OPENROUTER_API_KEY"),
        "brain": brain,                                  # 'gemini' | 'openrouter' | None
        "fish": set("FISH_API_KEY"),
        "perplexity": set("PERPLEXITY_API_KEY") or
                      (Path.home() / ".dante" / "pplx_computer_token.json").exists(),
        "stripe": set("STRIPE_SECRET_KEY"),
        "google": bool(ENV.get("GOOGLE_CLIENT_ID")) or
                  (Path.home() / ".dante" / "google_token.json").exists(),
        "mode": "LIVE" if brain else "DEMO",
    }


def any_text_call(messages, model, tools=None, allow_fallback=True):
    """One non-stream completion helper (no history side-effects).
    Failover chain: provider-internal fallback model, then cross-provider."""
    client, provider = _get_client()
    try:
        return client.chat.completions.create(
            model=model, messages=messages, tools=tools or None, stream=False,
            temperature=state.config["brain"]["temperature"],
            extra_body=_extra_body(model) or None)
    except Exception as e:
        if not allow_fallback:
            raise
        # 1: internal fallback model on the same provider
        fb = state.config["brain"].get(f"{provider}_fallback")
        if fb and fb != model:
            print(f"[server] {model} failed ({e.__class__.__name__}) — "
                  f"fallback -> {fb}", flush=True)
            return any_text_call(messages, fb, tools, allow_fallback=False)
        # 2: whole other provider — backup key last (gemini/openrouter may be keyless)
        nxt = next_provider(provider)
        if nxt is None and os.environ.get("NVIDIA_BACKUP_API_KEY") \
                and provider != "nvidia_backup":
            nxt = "nvidia_backup"
        if nxt:
            fb2 = state.config["brain"].get(
                f"{nxt}_dt_model" if state.devil_trigger else
                f"{nxt}_{'tool' if tools else 'fast'}_model")
            print(f"[server] {provider}:{model} failed ({e.__class__.__name__}) — "
                  f"cross-provider -> {nxt}:{fb2}", flush=True)
            client2, _ = _get_client(nxt)
            try:
                return client2.chat.completions.create(
                    model=fb2, messages=messages, tools=tools or None,
                    stream=False, temperature=state.config["brain"]["temperature"],
                    extra_body=_extra_body(fb2) or None)
            except Exception as e2:
                raise e2 from e
        raise


def capabilities_block() -> str:
    """Dante's live self-knowledge — built from real state every turn,
    so he always knows what's installed and never goes stale."""
    t = keys_truth()
    names = sorted({s["function"]["name"] for s in mcp_tools.schemas()})
    g_tok = (Path.home() / ".dante" / "google_token.json").exists()
    p_tok = (Path.home() / ".dante" / "pplx_computer_token.json").exists()
    pplx = ("REST API key set" if (ENV.get("PERPLEXITY_API_KEY") or os.environ.get("PERPLEXITY_API_KEY"))
            else ("Computer MCP authorized but plan-blocked (insufficient_credits) — "
                  "FREE fallback chain active: Gemini Google-Search grounding, then DuckDuckGo"
                  if p_tok else "not configured"))
    lines = [
        "=== LIVE CAPABILITIES (auto-generated truth — never claim otherwise) ===",
        "=== NOW ===",
        now_line(),
        f"- brain: provider '{t['brain']}' ({t['mode']} mode); Devil Trigger swaps to the heavy model",
        f"- google oauth: {'AUTHORIZED — calendar, gmail, youtube channel stats all live' if g_tok else 'not authorized'}",
        f"- playwright mcp: INSTALLED — real local browser (navigate/click/type/fill/screenshot), tested on amazon.com and amazon.co.uk incl. add-to-basket",
        f"- perplexity: {pplx}",
        f"- stripe: {'configured' if t['stripe'] else 'NOT configured yet (no key)'}",
        f"- voice: Fish Audio TTS (master's key), one Dante voice + one Vergil voice — Vergil mode switches theme AND voice; fallback edge-tts + macOS say",
        "- memory: persistent — one encrypted WAL store (memory/memory.db) holds conversation, RAG, standing rules and day summaries",
        f"- tools ({len(names)}): {', '.join(names)}",
        "- perception: camera/mic feed live in the HUD, but recognition (face/voiceprint) not built yet — never pretend you saw or heard the master",
        "- keyboard shortcuts in HUD: J = Devil Trigger, M = music vault; Vergil Mode = button only",
    ]
    profile = ROOT / "memory" / "master_profile.md"
    from . import obsidian                       # vault is source of truth if present
    obsidian.seed_master_if_missing(profile)
    vault_master = obsidian.read_master()
    if vault_master:
        lines.append("=== MASTER'S FILE (who you serve — may be edited live in Obsidian) ===\n"
                     + vault_master)
    elif profile.exists():
        lines.append("=== MASTER'S FILE (who you serve) ===\n" + profile.read_text())
    return "\n".join(lines)


# fired server-side: small models skip tool_calls and just *say*
# "[tools used: ...]" — search intent must not depend on their discipline
_SEARCH_INTENT = re.compile(
    r"\b(news|latest|breaking|who won|who is|what is|when did|where is|how is "
    r"my|price|weather|score|stock|trending|today|current|release date|"
    r"search|look up|google)\b", re.I)
_LOCAL_INTENT = re.compile(
    r"\b(calendar|email|mail|instagram|youtube|reminder|schedule|who are you|"
    r"about you)\b", re.I)
# country words are location, not a web search — kept out of the search router
from .mcp_tools import _COUNTRY_INDEX  # noqa: E402  (shared country map)

# ------------------------------------------------------------- RAG retrieval --
def _rag_context(text: str, k: int = 4) -> str:
    """Relevance retrieval over memory/memory.db — FTS5 BM25 + recency, one
    connected store (rag-blueprint's hybrid search at one-table scale).
    shortcut: lexical terms only, no embeddings — upgrade to vectors when an
    embedding key lands."""
    try:
        terms = state.memory.query_terms(text)
        if len(terms) < 2:
            return ""
        out = state.memory.search(terms, k)
    except Exception:
        return ""
    if not out:
        return ""
    return ("\n### RELEVANT MEMORY (retrieved from older conversations, "
            "by relevance):\n" + "\n---\n".join(out))


def _safe_json(raw: str):
    """Parse a tool dispatch result, falling back to a text blob."""
    try:
        return json.loads(raw)
    except Exception:
        return {"text": raw[:400]}


# ------------------------------------------------- long-term memory digest ---
_RULE_HINT = re.compile(
    r"\b(always|never|remember|from now on|prefer|preferably|i like|i hate|i love|"
    r"don'?t|do not|keep in mind|note that|make sure|my (?:name|birthday|email|"
    r"phone|address|birthday|timezone|home))\b", re.I)


def _update_memory_digest(user_text: str):
    """Capture stated rules/preferences in the store: newest first, deduped,
    capped (HeyClicky's memory.md idea, now rows in memory.db)."""
    try:
        if not _RULE_HINT.search(user_text or ""):
            return
        state.memory.add_rule(user_text, said_at=time.strftime("%Y-%m-%d"))
    except Exception:
        pass                                    # memory is best-effort, never crash


def _rollup_day(model: str):
    """Close out finished days: summarise their turns and link them to the
    real-world events researched for that date (VoiceOS' agent_day_summaries
    idea + source-grounded knowledge). Drains the backlog one day at a time —
    each day is claimed first so two workers can't research it twice, and the
    reply never waits for it (runs in a daemon thread)."""
    while True:
        day = None
        try:
            day = state.memory.claim_day()
            if not day:
                return
            turns = state.memory.day_messages(day)
            # what actually happened in the world that day — grounded, with sources
            world = ""
            try:
                raw = mcp_tools.dispatch("perplexity_ask", {
                    "question": f"Top major world events of {day} "
                                f"(politics, markets, tech, science) — 5 bullets, "
                                f"each with its source"})
                world = json.dumps(json.loads(raw))[:1500]
            except Exception:
                world = ""                           # offline -> summary alone is fine
            res = any_text_call(
                [{"role": "system", "content":
                    "You compress one day of a personal assistant's conversations "
                    "into at most 5 tight bullets: facts learned about the user, "
                    "tasks done, standing commitments. Then append one line "
                    "'WORLD: ' with the major real-world events of that day drawn "
                    "from the research provided, so the day's memory links the "
                    "user's life to what happened in the world. No preamble."},
                 {"role": "user", "content":
                    f"DAY {day}\nCONVERSATIONS:\n" + "\n".join(turns)
                    + ("\nRESEARCH:\n" + world if world else "")}],
                model, None, allow_fallback=False)
            state.memory.put_summary(day, res.choices[0].message.content or "")
        except Exception:
            if day:
                state.memory.release_day(day)       # failed -> retry next turn
            return                                  # best-effort, never raises


# one reply at a time: history read -> (model, minutes) -> push user/assistant
# must stay adjacent, or a restart replays user,user,assistant,assistant
_REPLY_LOCK = threading.Lock()


def persona_final_reply(text: str):
    """Full processor loop: intent -> (model w/ tools) -> dispatch -> fuse."""
    tools = mcp_tools.schemas()
    model = _route(state.config, state, True)
    tool_results = []
    # routers, most specific first: instagram -> markets -> browse -> search.
    # fired server-side because small models skip tool_calls and just *say*
    # "[tools used: ...]"
    # "my instagram" — pull the handle from the Master's File
    if re.search(r"\bmy insta(gram)?\b", text, re.I):
        from . import obsidian
        m = re.search(r"Instagram:.*?@([A-Za-z0-9_.]+)",
                      obsidian.read_master() or "", re.I)
        if m:
            raw = mcp_tools.dispatch("instagram_profile", {"handle": m.group(1)})
            try:
                tool_results.append({"name": "instagram_profile",
                                     "result": json.loads(raw)})
            except Exception:
                tool_results.append({"name": "instagram_profile",
                                     "raw": raw[:400]})
    # markets — Trader pre-fires the index board (+ per-company/country when named)
    elif re.search(r"\b(stocks?|shares?|markets?|nifty|nikkei|ftse|s&p|nasdaq|"
                   r"dow jones)\b", text, re.I):
        company = ""
        m = re.search(r"\b(?:stock|shares?|price)\s+(?:of|for)\s+"
                      r"([A-Za-z][A-Za-z0-9 .&'-]{1,24})", text, re.I)
        if not m:
            m = re.search(r"\bhow (?:is|are) ([A-Za-z][A-Za-z0-9 .&'-]{1,24}?)\s+"
                          r"(?:stocks?|shares?)\b", text, re.I)
        if m:
            company = m.group(1).strip()
        # named country words only — 2-letter ISO codes collide with English
        # ("in the markets") and are reserved for the locale-based home detect
        country = next((w for w in text.lower().split()
                        if (len(w) > 2 or w == "uk")
                        and w.strip(".,!?") in _COUNTRY_INDEX), "")
        args = {"company": company} if company else \
            ({"indices": country} if country else {"indices": "major"})
        raw = mcp_tools.dispatch("stock_market", args)
        try:
            tool_results.append({"name": "stock_market", "result": json.loads(raw)})
        except Exception:
            tool_results.append({"name": "stock_market", "raw": raw[:400]})
    # shopping: a price tag + shopping words -> self-acting store scrape
    elif re.search(r"[£$€₹]\s?\d", text) and re.search(
            r"\b(shoes?|sneakers?|shop|store|buy|order|products?|prices?|"
            r"under|between)\b", text, re.I):
        dom = re.search(r"\b((?:[a-z0-9-]+\.)+(?:com|net|org|io|dev|ai|co|me|"
                        r"gg|app|xyz|in|uk|news|info))\b", text, re.I)
        if dom:
            mn = mx = 0.0
            nums = re.findall(r"[£$€₹]\s?([\d,]+(?:\.\d{1,2})?)", text)
            if nums:
                vals = sorted(float(n.replace(",", "")) for n in nums)
                mn, mx = vals[0], vals[-1]
            qwords = re.search(r"\b(?:shoes?|sneakers?|shirts?|watches?|bags?|"
                               r"jackets?|hoodies?|pants?|tees?)\b", text, re.I)
            raw = mcp_tools.dispatch("shop_search", {
                "url": "https://" + dom.group(1).lower(),
                "query": qwords.group(0) if qwords else "",
                "min_price": mn, "max_price": mx})
            try:
                tool_results.append({"name": "shop_search", "result": json.loads(raw)})
            except Exception:
                tool_results.append({"name": "shop_search", "raw": raw[:400]})
    # Mac control: screenshot requests + "open the app" (no domain = app, not web)
    elif re.search(r"\b(screenshot|what'?s on my screen|what do you see)\b",
                   text, re.I):
        raw = mcp_tools.dispatch("mac_control", {"action": "screenshot"})
        try:
            tool_results.append({"name": "mac_control", "result": json.loads(raw)})
        except Exception:
            tool_results.append({"name": "mac_control", "raw": raw[:400]})
    elif re.search(r"\b(open|launch|start)\b", text, re.I) and not re.search(
            r"\b((?:[a-z0-9-]+\.)+(?:com|net|org|io|dev|ai|co|me|gg|app|xyz|"
            r"in|uk|news|info))\b", text, re.I):
        m = re.search(r"\b(?:open|launch|start)\s+(?:the\s+)?(?:app\s+)?"
                      r"([A-Za-z0-9 .]{1,28})", text, re.I)
        if m:
            raw = mcp_tools.dispatch("mac_control",
                                     {"action": "open_app", "arg": m.group(1).strip()})
            try:
                tool_results.append({"name": "mac_control", "result": json.loads(raw)})
            except Exception:
                tool_results.append({"name": "mac_control", "raw": raw[:400]})
    # WhatsApp — reads stay local (sqlite), sends pass Royalguard (draft-first)
    elif re.search(r"\bwhatsapp\b", text, re.I):
        m = re.search(r"\b(?:send|text|reply)\b.*?\bto\s+([A-Za-z0-9 +@.-]{2,30}?)"
                      r"\s+(?:saying|that|about|:)\s*(.+)", text, re.I)
        if m:
            raw = mcp_tools.dispatch("whatsapp_send_message",
                                     {"recipient": m.group(1).strip(),
                                      "message": m.group(2).strip()[:500]})
            tool_results.append({"name": "whatsapp_send_message",
                                 "result": _safe_json(raw)})
        elif re.search(r"\b(search|find|what did|look for|when did)\b", text, re.I):
            q = re.sub(r"\b(whatsapp|search|find|look|for|messages?|my|the|in|"
                       r"on|what did|when did|about)\b", " ", text, flags=re.I)
            raw = mcp_tools.dispatch("whatsapp_search_messages",
                                     {"query": " ".join(q.split())[:40]})
            tool_results.append({"name": "whatsapp_search_messages",
                                 "result": _safe_json(raw)})
        else:
            raw = mcp_tools.dispatch("whatsapp_list_recent_chats", {})
            tool_results.append({"name": "whatsapp_list_recent_chats",
                                 "result": _safe_json(raw)})
    # live sports — keyless ESPN, before news ("who won the match" ≠ news topic)
    elif re.search(r"\b(sport|cricket|nba|nfl|football|soccer|epl|premier league|"
                   r"la liga|champions league|ipl|fifa|f1|formula 1|formula one|"
                   r"grand prix)\b", text, re.I) \
            and re.search(r"\b(score|scores|live|match|game|games|today|tonight|"
                          r"yesterday|result|results|vs|versus|who won|winning|"
                          r"race|races|next race|standings|championship|schedule)\b",
                          text, re.I):
        lm = re.search(r"\b(nba|nfl|epl|premier league|la liga|champions league|"
                       r"cricket|ipl|football|soccer|f1|formula 1|formula one|"
                       r"grand prix)\b", text, re.I)
        raw = mcp_tools.dispatch("sports_scores",
                                 {"league": lm.group(1).lower() if lm else "cricket"})
        tool_results.append({"name": "sports_scores", "result": _safe_json(raw)})
    # general news — before generic search; world stories were invisible without this
    elif re.search(r"\b(news|breaking|headlines|what happened|what'?s happening)\b",
                   text, re.I):
        topic = re.sub(r"[?!.]+$", "", text.strip())
        topic = re.sub(r"\b(news|breaking|headlines|latest|today|about|tell|me|"
                       r"the|what happened|what'?s|what|is|happening|any|on|now|"
                       r"with|for|there|in|dante|vergil|hey|hello|please)\b", " ",
                       topic, flags=re.I)
        # wake names/punctuation left behind would make Google News search the
        # *name* ("Dante") and return obituaries & academy newsletters
        topic = re.sub(r"[^A-Za-z0-9 ]", " ", topic)
        topic = " ".join(topic.split())[:60]
        raw = mcp_tools.dispatch("news_now", {"topic": topic})
        try:
            tool_results.append({"name": "news_now", "result": json.loads(raw)})
        except Exception:
            tool_results.append({"name": "news_now", "raw": raw[:400]})
    # and for "browse/open <domain>" — same discipline problem, same fix
    elif re.search(r"\b(browse|open|go to|visit|look at|check out)\b", text, re.I):
        dom = re.search(r"\b((?:[a-z0-9-]+\.)+(?:com|net|org|io|dev|ai|co|me|"
                        r"gg|app|xyz|in|uk|news|info))\b", text, re.I)
        if dom:
            raw = mcp_tools.dispatch("playwright_browse",
                                     {"url": "https://" + dom.group(1).lower()})
            try:
                tool_results.append({"name": "playwright_browse",
                                     "result": json.loads(raw)})
            except Exception:
                tool_results.append({"name": "playwright_browse",
                                     "raw": raw[:400]})
    # generic web search — deliberately LAST so specific intents win first
    elif _SEARCH_INTENT.search(text) and not _LOCAL_INTENT.search(text):
        raw = mcp_tools.dispatch("perplexity_ask", {"question": text})
        try:
            tool_results.append({"name": "perplexity_ask", "result": json.loads(raw)})
        except Exception:
            tool_results.append({"name": "perplexity_ask", "raw": raw[:400]})
    # 1. Core identity (the Master's Profile)
    master_info = ""
    from . import obsidian
    vault_master = obsidian.read_master()
    if vault_master:
        master_info = "### MASTER PROFILE (YOUR SOURCE OF TRUTH):\n" + vault_master
    else:
        profile_path = ROOT / "memory" / "master_profile.md"
        if profile_path.exists():
            master_info = "### MASTER PROFILE:\n" + profile_path.read_text()

    # 2. Task Context (current goal/active thread)
    # We summarize the last few turns of history as the 'Active Task'
    active_context = ""
    if state.history:
        recent = state.history[-5:]
        active_context = "### CURRENT ACTIVE CONTEXT:\n" + "\n".join(
            f"{t['role']}: {t['content'][:100]}..." for t in recent)

    digest = ""
    try:
        rules = state.memory.rules()
        if rules:
            digest = ("\n\n### MASTER'S STANDING RULES (digested memory — "
                      "obey these):\n" + "\n".join("- " + r for r in rules))
    except Exception:
        digest = ""

    world = ""
    try:
        summary = state.memory.latest_summary()
        if summary:
            world = ("\n\n### RECENT DAY SUMMARY "
                     "(your memory linking that day to real-world events):\n"
                     + summary)
    except Exception:
        world = ""

    base_msgs = [
        {"role": "system", "content": master_info + digest + world + "\n\n"
         + active_context
         + _rag_context(text) + "\n\n" + load_persona(state.vergil)
         + "\n\n" + capabilities_block()},
        *state.history,
        {"role": "user", "content": text},
    ]
    import random as _r
    agent = roster.dispatch_style(text)
    try:
        first = any_text_call(base_msgs, model, tools)
    except MissingKeyError:
        return {
            "mode": "DEMO", "devil_trigger": state.devil_trigger,
            "agent": agent.name if agent else None,
            "reply": demo_line(text), "tools": [],
        }
    except Exception as e:
        return {
            "mode": keys_truth()["mode"], "devil_trigger": state.devil_trigger,
            "agent": agent.name if agent else None,
            "reply": f"(brain error, honest mode) The {e.__class__.__name__} hit mid-fight: {e}",
            "tools": [],
        }
    try:
        msg = first.choices[0].message
        if msg.tool_calls or tool_results:   # pre-fired search counts too
            # run the tools, fuse the results into a second speakable reply
            # NOTE: raw tool protocol (assistant tool_calls / role:"tool")
            # is NEVER stored in state.history — Gemini's OpenAI-compat layer
            # chokes on it next turn ("function_response.name cannot be
            # empty" -> 400). History gets a speakable summary instead.
            for call in (msg.tool_calls or []):
                args = json.loads(call.function.arguments or "{}")
                raw = mcp_tools.dispatch(call.function.name, args)
                try:
                    tool_results.append({"name": call.function.name,
                                         "result": json.loads(raw)})
                except Exception:
                    tool_results.append({"name": call.function.name, "raw": raw[:400]})
            # fuse results via a plain system ledger — this shape is accepted
            # by every provider (raw tool_call/tool message history is not)
            ledger = "\n".join(
                f'- {t["name"]}: '
                + (json.dumps(t["result"]) if "result" in t
                   else str(t.get("raw", ""))[:400])
                for t in tool_results) or "(no tools fired)"
            # fusion voice follows the active mode — Vergil must not smirk
            who, style = (("Vergil", "cold, precise, and concise — no smirking, "
                            "no stage directions, stillness")
                          if state.vergil else
                          ("Dante", "natural, cocky, and concise"))
            fused = any_text_call(
                base_msgs + [{"role": "system", "content":
                    f"TOOL RESULTS (machine output). "
                    f"CRITICAL: Do NOT dump raw JSON or long lists of links to the user. "
                    f"You are {who} — synthesise the information into a {style} reply. "
                    f"Extract the most relevant answer and present it as a human would. "
                    f"If you are listing products, pick the best match or top 3. "
                    f"Use markdown bolding for key details. "
                    f"RESULT DATA:\n" + ledger}],
                model, None)
            reply_text = fused.choices[0].message.content or msg.content or ""
            if not reply_text.strip():
                # provider returned empty content (seen: gemini fusion pass)
                if tool_results:
                    reply_text = ("(tools fired, brain went quiet — honest mode) "
                                  "Tool output: " + ledger[:600])
                else:
                    reply_text = ("(empty reply from the brain — honest mode. "
                                  "Ask again / rephrase and I'll take another run at it.)")
        else:
            reply_text = msg.content or ""
    except MissingKeyError:
        return {
            "mode": "DEMO", "devil_trigger": state.devil_trigger,
            "agent": agent.name if agent else None,
            "reply": demo_line(text), "tools": [],
        }
    except Exception as e:
        return {
            "mode": keys_truth()["mode"], "devil_trigger": state.devil_trigger,
            "agent": agent.name if agent else None,
            "reply": f"(brain error mid-fuels, honest mode) {e.__class__.__name__}: {e}",
            "tools": tool_results,
        }
    state.push("user", text)
    _update_memory_digest(text)
    # Bolt parrots "[tools used: …]" from history into fresh replies — strip it
    reply_text = re.sub(r"\s*\[tools used:[^\]]*\]", "", reply_text, flags=re.I)
    used = ", ".join(t["name"] for t in tool_results)
    summary = reply_text if not used else f"{reply_text}\n[tools used: {used}]"
    state.push("assistant", summary)
    # close out finished days in the background — a reply never waits on a
    # research call (the old inline call stalled the first 8 turns by minutes)
    threading.Thread(target=_rollup_day, args=(model,), daemon=True).start()
    return {"mode": keys_truth()["mode"], "devil_trigger": state.devil_trigger,
            "model": model, "agent": agent.name if agent else None,
            "reply": reply_text, "tools": tool_results}


# ------------------------------------------------- background task runner -----
_MIC_PUSH = {"n": 0}    # Ctrl+Opt+A global hotkey counter — HUD polls /mic_flag
_TASK = {"id": 0, "status": "idle", "text": "", "reply": "", "tools": [],
         "started": 0.0}
_TASK_LOCK = threading.Lock()   # check-then-set: two POSTs /task at once


def _make_plan(task_text: str) -> list:
    """HeyClicky's update_plan idea: the model authors the stages, the HUD
    highlights the current one. Best-effort — degrades to trail-only board."""
    try:
        model = _route(state.config, state, False)
        msgs = [
            {"role": "system", "content":
                "You turn a task into a short visual plan. Reply ONLY a JSON "
                "array of 3-5 short stage strings (max 5 words each). First "
                "stage = gather/research what's needed, last stage = report "
                "back to the master. No other text."},
            {"role": "user", "content": task_text[:300]},
        ]
        r = any_text_call(msgs, model, tools=None)
        txt = (r.choices[0].message.content or "").strip()
        m = re.search(r"\[.*\]", txt, re.S)
        if m:
            stages = json.loads(m.group(0))[:5]
        else:
            # Bolt sometimes ignores the JSON instruction — accept line stages
            stages = [re.sub(r"^\s*(?:[-*\d.]+\s*)", "", l).strip()
                      for l in txt.splitlines() if l.strip()][:5]
        plan = [{"stage": str(s)[:44], "status": "pending"} for s in stages]
        if plan:
            plan[0]["status"] = "active"
        return plan
    except Exception:
        return []


# tool -> stage keyword map: what a tool firing says about which stage is live
_STAGE_WORDS = {
    ("playwright_browse", "shop_search"):
        ("brows", "scan", "gather", "collect", "search", "find", "shop",
         "web", "site", "pull", "research", "check", "store", "price"),
    ("news_now", "sports_scores", "stock_market"):
        ("check", "gather", "news", "score", "market", "research", "fetch",
         "current"),
    ("mac_control",):
        ("act", "open", "execute", "do ", "run", "control"),
    ("whatsapp_list_recent_chats", "whatsapp_search_messages",
     "whatsapp_send_message"):
        ("whatsapp", "message", "send", "chat", "reply"),
}


def _advance_plan(plan: list, trail: list):
    """Highlight the stage the task is really in, from the tool trail."""
    if not plan:
        return
    cur = 0
    for tool, _detail in trail:
        idx = None
        for names, words in _STAGE_WORDS.items():
            if tool in names:
                idx = next((i for i, st in enumerate(plan)
                            if any(w in st["stage"].lower() for w in words)), None)
                break
        if idx is None:                     # unknown tool: walk forward one stage
            idx = min(cur + 1, len(plan) - 1)
        cur = max(cur, idx)
    for i, st in enumerate(plan):
        st["status"] = "done" if i < cur else ("active" if i == cur else "pending")


def task_start(text: str) -> dict:
    """Hand a long job to a worker thread; Dante reports back when it's done."""
    import threading
    with _TASK_LOCK:                      # check-then-set must be atomic
        if _TASK["status"] == "running":
            return {"status": "busy", "current": _TASK["text"][:80]}
        _TASK.update({"id": _TASK["id"] + 1, "status": "running", "text": text,
                      "reply": "", "tools": [], "started": time.time(),
                      "board_from": len(mcp_tools._DISPATCH_LOG),
                      "plan": []})
    def _work():
        try:
            _TASK["plan"] = _make_plan(text)    # agent-authored visual plan
            with _REPLY_LOCK:          # serializes vs HUD /ask — history stays
                res = persona_final_reply(text)   # paired user/assistant
            plan = _TASK.get("plan") or []
            for st in plan:                     # everything done on completion
                st["status"] = "done"
            _TASK.update({"status": "done", "reply": res.get("reply", ""),
                          "tools": res.get("tools", [])})
        except Exception as e:
            _TASK.update({"status": "done",
                          "reply": f"(task crashed honestly) {e.__class__.__name__}: {e}",
                          "tools": []})
    threading.Thread(target=_work, daemon=True).start()
    return {"status": "running", "id": _TASK["id"],
            "ack": "On it. I'll report back when it's done."}


def task_status() -> dict:
    t = dict(_TASK)
    t["elapsed"] = round(time.time() - _TASK["started"], 1) \
        if _TASK["status"] == "running" else None
    # Visual Board: live trail of what the task has done so far
    since = _TASK.get("board_from", 0)
    trail = [(name, brief) for ts, name, brief in mcp_tools._DISPATCH_LOG[since:][-8:]]
    t["board"] = [{"tool": name, "detail": brief, "ago": round(time.time() - ts, 1)}
                  for ts, name, brief in mcp_tools._DISPATCH_LOG[since:][-8:]] \
        if _TASK["status"] == "running" else []
    _advance_plan(_TASK.get("plan") or [], trail) if _TASK["status"] == "running" else None
    t["plan"] = _TASK.get("plan") or []
    t["activity"] = mcp_tools.activity_snapshot()
    return t


def demo_line(text: str) -> str:
    import random as _r
    lines = ["(demo brain) Ask me again once the GEMINI_API_KEY is in .env — "
             "till then I only know how to look good.",
             f"(demo brain) Heard: '{text[:40]}…'. The real brain wants its key.",
             "(demo brain) Square jaw. No brain. Working on it — add the key."]
    return _r.choice(lines)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):  # quiet
        return

    def _bytes_out(self, data, ctype):
        try:
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass          # browser tab closed mid-download — not an error

    def _json(self, payload, code=200):
        body = json.dumps(payload).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self._bytes_out(body, "application/json")

    def _read_body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n) or b"{}")

    def do_GET(self):
        p = self.path.split("?")[0]
        if p in ("/", "/hud", "/hud/"):
            self.send_response(302)
            self.send_header("Location", "/hud/index.html")
            self.end_headers()
            return
        if p == "/mic_flag":
            out = {"n": _MIC_PUSH["n"],
                   "activity": mcp_tools.activity_snapshot()}
            # mirror the gesture badge — but only fresh ones, or the HUD
            # would re-show a stale label on every 1.2s poll forever
            try:
                hf = Path("/tmp/dante_hud.json")
                d = json.loads(hf.read_text()) if hf.exists() else {}
                if time.time() - d.get("gesture_at", 0) < 3:
                    out["gesture"] = d.get("gesture")
            except Exception:
                pass
            return self._json(out)
        if p == "/task_status":
            return self._json(task_status())
        if p == "/state":
            t = keys_truth()
            t.update({"devil_trigger": state.devil_trigger,
                      "vergil": state.vergil,
                      "master_present": state.master_present})
            # a fresh special line on every poll — intro follows the mode
            import random as _r
            sl = state.config.get("special_lines", {})
            t["special_line"] = _r.choice(sl.get("vergil" if state.vergil else "intro",
                                                 ["This party's getting crazy! Let's rock!!"]))
            t["dt_line"] = _r.choice(sl.get("dt", ["Devil Trigger."]))
            t["activity"] = mcp_tools.activity_snapshot()
            return self._json(t)
        if p.startswith("/hud/"):
            rel = p[len("/hud/"):]
            f = (ROOT / "hud" / rel).resolve()
            # os.sep: plain startswith also matches sibling "hud-app/"
            if f.is_file() and str(f).startswith(str(ROOT / "hud") + os.sep):
                ctype = {".html": "text/html", ".js": "text/javascript",
                         ".css": "text/css", ".png": "image/png",
                         ".ico": "image/x-icon", ".svg": "image/svg+xml"
                         }.get(f.suffix, "text/plain")
                data = f.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self._bytes_out(data, ctype)
                return
            return self._json({"error": f"no file {p}"}, 404)
        self._json({"error": f"no route {p}"}, 404)

    def do_POST(self):
        # CSRF: any page can send a no-cors text/plain POST — only this
        # machine's own HUD (or a header-less client like curl) may flip state
        o = (self.headers.get("Origin") or "").rstrip("/")
        if o and not o.endswith(("//localhost:8765", "//127.0.0.1:8765")):
            return self._json({"error": "forbidden origin"}, 403)
        try:
            body = self._read_body()
        except Exception:
            return self._json({"error": "bad json"}, 400)
        p = self.path.split("?")[0]
        if p == "/ask":
            with _REPLY_LOCK:
                return self._json(
                    persona_final_reply(str(body.get("text", ""))[:2000]))
        if p == "/task":
            return self._json(task_start(str(body.get("text", ""))[:2000]))
        if p == "/mic_push":
            _MIC_PUSH["n"] += 1
            return self._json({"pushed": True})
        if p == "/task_status":
            return self._json(task_status())
        if p == "/dt":
            state.devil_trigger = bool(body.get("on"))
            return self._json({"devil_trigger": state.devil_trigger,
                               "model": _route(state.config, state, False)})
        if p == "/vergil":
            state.vergil = bool(body.get("on"))
            return self._json({"vergil": state.vergil})
        if p == "/speak":
            text = str(body.get("text", ""))[:500]
            try:
                mp3, mime, provider = tts.generate(text, vergil=state.vergil)
            except Exception as e:
                return self._json({"error": f"tts unavailable: {e}"}, 503)
            self.send_response(200)
            self.send_header("Content-Type", mime)
            self.send_header("X-Dante-Voice", provider)
            self.send_header("Content-Length", str(len(mp3)))
            self.end_headers()
            self.wfile.write(mp3)
            return
        return self._json({"error": f"no route {p}"}, 404)


def main(port: int = 8765):
    print(f"[dante.server] {keys_truth()['mode']} mode — http://localhost:{port}/hud/")
    print(f"[dante.server] keys: { {k for k, v in keys_truth().items() if v is True} }")
    ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()


if __name__ == "__main__":
    main(port=int(sys.argv[1]) if len(sys.argv) > 1 else 8765)
