"""MCP tool layer: OpenAI function-call schemas + dispatch to MCP servers.

Arms exposed to the brain (9 MCP-backed tools):
  calendar / gmail            -> Google Workspace MCPs (OAuth, Developer Preview)
  perplexity                  -> Perplexity MCP (or direct REST fallback) ✅
  playwright                  -> Playwright MCP (npx stdio) 🧪
  whatsapp                    -> lharries/whatsapp-mcp (LOCAL sqlite — private,
                                 first-party protocol via whatsmeow; ToS risk ⚠️)
  stripe (revenue)            -> official remote mcp.stripe.com (OAuth/key) 💰
  meetings                    -> Google Calendar MCP for Meet links; Zoom official
                                 MCP for Zoom rooms (search_meetings)

Status markers:
  ✅ works with just an API key
  ⚠️ needs OAuth / ToS caution — see mcp.json notes
  🧪 needs node/npx installed
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path
import urllib.parse
from pathlib import Path

import requests
from dotenv import load_dotenv

from . import perplexity_computer

load_dotenv()

# ---------------------------------------------------------------- schemas ---
TOOL_SCHEMAS = [
    {
        "type": "function",
        "function": {
            "name": "calendar_list_events",
            "description": "List calendar events for a day. Dante's mission board.",
            "parameters": {
                "type": "object",
                "properties": {
                    "date": {"type": "string", "description": "YYYY-MM-DD, default today"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "calendar_create_event",
            "description": "Create a calendar event (Royalguard reviews before firing).",
            "parameters": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "date": {"type": "string", "description": "YYYY-MM-DD"},
                    "start_time": {"type": "string", "description": "HH:MM, 24h"},
                    "duration_minutes": {"type": "integer", "default": 30},
                },
                "required": ["title", "date", "start_time"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "gmail_search_threads",
            "description": "Search Gmail threads. Use Gmail operators like is:unread.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "default": "is:unread"},
                    "limit": {"type": "integer", "default": 5},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "gmail_create_draft",
            "description": "Create an email draft. NEVER sends.",
            "parameters": {
                "type": "object",
                "properties": {
                    "to": {"type": "string"},
                    "subject": {"type": "string"},
                    "body": {"type": "string"},
                },
                "required": ["to", "subject", "body"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "perplexity_search",
            "description": "Fast web search with citations. Trickster's scout report.",
            "parameters": {
                "type": "object",
                "properties": {"query": {"type": "string"}},
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "perplexity_research",
            "description": "Deep research report (minutes). Devil Trigger material.",
            "parameters": {
                "type": "object",
                "properties": {"query": {"type": "string"}},
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "playwright_browse",
            "description": "Open a URL in a real browser and return page text.",
            "parameters": {
                "type": "object",
                "properties": {"url": {"type": "string"}},
                "required": ["url"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "whatsapp_list_recent_chats",
            "description": "List recent WhatsApp chats from the LOCAL sqlite store.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "whatsapp_search_messages",
            "description": "Search your WhatsApp message history locally.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string"},
                    "chat_id": {"type": "string", "description": "optional chat JID to scope the search"},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "whatsapp_send_message",
            "description": "Send a WhatsApp text message. Royalguard reviews before firing — NEVER send without being asked.",
            "parameters": {
                "type": "object",
                "properties": {
                    "recipient": {"type": "string", "description": "phone number or chat JID"},
                    "message": {"type": "string"},
                },
                "required": ["recipient", "message"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "revenue_overview",
            "description": "Stripe balance, recent payments, MRR snapshot. Bump in revenue.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "meetings_list_upcoming",
            "description": "Upcoming meetings for a date — pulls from the calendar (Meet/Zoom links included).",
            "parameters": {
                "type": "object",
                "properties": {"date": {"type": "string", "description": "YYYY-MM-DD, default today"}},
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "perplexity_ask",
            "description": "Ask Perplexity (live web search + cited answer). Quick questions, news, facts.",
            "parameters": {
                "type": "object",
                "properties": {"question": {"type": "string"}},
                "required": ["question"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "perplexity_computer_task",
            "description": "Give Perplexity's CLOUD BROWSER a task — it browses, clicks, reads pages and reports back. Slow (minutes) but powerful. Use for multi-step web research that plain search can't do.",
            "parameters": {
                "type": "object",
                "properties": {"task": {"type": "string", "description": "the browsing task in plain language"}},
                "required": ["task"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "instagram_profile",
            "description": "Public stats for an Instagram profile: followers, following, post count, bio. No password needed — reads the public page.",
            "parameters": {
                "type": "object",
                "properties": {"handle": {"type": "string", "description": "Instagram username without the @"}},
                "required": ["handle"],
            },
        },
    },
    # ------------------------------------------------- Mac control (gated) -----
    {
        "type": "function",
        "function": {
            "name": "mac_control",
            "description": "Control the master's Mac: open_app (launch an application), screenshot (see the master's screen live in the HUD), say (speak aloud via macOS voice), volume (0-100), or shell (allowlisted read-only inspection: ls, cat, ps, df, mdfind...). Destructive or secret-touching actions are refused by design.",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "description": "open_app | screenshot | say | volume | shell"},
                    "arg": {"type": "string", "description": "App name for open_app, text for say, 0-100 for volume, command for shell"},
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "shop_search",
            "description": "Opens a store website, runs its product search, scrapes product names + prices, and filters by price range. Returns matching products so you never need to ask the user what to click.",
            "parameters": {
                "type": "object",
                "properties": {
                    "url": {"type": "string", "description": "Store base URL, e.g. https://uk.puma.com/uk/en"},
                    "query": {"type": "string", "description": "What to search for, e.g. 'shoes'"},
                    "min_price": {"type": "number", "description": "Minimum price (same currency as the site)"},
                    "max_price": {"type": "number", "description": "Maximum price"},
                },
                "required": ["url"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "sports_scores",
            "description": "Live scores and today's matches for cricket, NBA, NFL, football (EPL, La Liga, Champions League). ESPN keyless.",
            "parameters": {
                "type": "object",
                "properties": {"league": {"type": "string", "description": "cricket (default), nba, nfl, football/epl, la liga, champions league"}},
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "news_now",
            "description": "Daily news, keyless. No args = today's top stories straight from top sources (BBC, NPR, Al Jazeera, DW, France 24, The Verge, Hacker News); topic = Google News search on that subject; source = just one source. Use for breaking/world/tech news, not finance.",
            "parameters": {
                "type": "object",
                "properties": {
                    "topic": {"type": "string", "description": "Optional subject, e.g. 'FAA ground stop'. Omit for today's top stories."},
                    "source": {"type": "string", "description": "Pull from one source only: BBC, NPR, Al Jazeera, DW, France 24, The Verge, Hacker News. Omit for the mixed top-stories feed."}
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "stock_market",
            "description": "Current levels, day change, 5-day trend and sparkline graphs for major stock indices (US S&P 500, UK FTSE 100, India Nifty 50, Japan Nikkei 225), or custom Yahoo symbols.",
            "parameters": {
                "type": "object",
                "properties": {"indices": {"type": "string", "description": "'major' for US/UK/India/Japan, or comma-separated Yahoo symbols like ^GSPC,^FTSE"}},
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "youtube_channel_stats",
            "description": "Your YouTube channel basics: title, subscribers, total views, video count.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "youtube_analytics",
            "description": "YouTube performance for the last N days: views, watch minutes, average view duration, subscribers gained.",
            "parameters": {
                "type": "object",
                "properties": {"days": {"type": "integer", "description": "lookback window in days, default 28"}},
            },
        },
    },
]


def schemas():
    return list(TOOL_SCHEMAS)


# ---------------------------------------------------------------- dispatch ---
_DISPATCH_LOG: list = []          # [(ts, tool, brief-arg)] — Visual Board trail
# Live tool activity — the HUD companion reads this (truth, not a timer).
_ACTIVE = {"n": 0, "screen": 0, "tool": "", "started": 0.0, "last_error": ""}
_SCALE = 120                       # a screenshot older than this is "stale"


def _is_screen_tool(name: str, args: dict) -> bool:
    return name == "playwright_browse" or (
        name == "mac_control" and str(args.get("action", "")).lower() == "screenshot")


def activity_snapshot() -> dict:
    """What is *actually* running right now, plus screenshot freshness."""
    import time
    now = time.time()
    shot = _SPARK_DIR / "live.png"
    age = round(now - shot.stat().st_mtime, 1) if shot.exists() else None
    return {
        "active": _ACTIVE["n"] > 0,
        "screen": _ACTIVE["screen"] > 0,
        "tool": _ACTIVE["tool"] if _ACTIVE["n"] > 0 else "",
        "elapsed": round(now - _ACTIVE["started"], 1) if _ACTIVE["n"] > 0 else None,
        "last_error": _ACTIVE["last_error"],
        "shot_age": age,
        "shot_fresh": age is not None and age < _SCALE,
    }


def dispatch(name: str, args: dict) -> str:
    """Brain calls this after the model emits a tool_call."""
    try:
        import time as _t
        brief = ""
        for k in ("query", "question", "url", "text", "arg", "action", "topic",
                  "source"):
            if args.get(k):
                brief = str(args[k])[:50]
                break
        _DISPATCH_LOG.append((_t.time(), name, brief))
        if len(_DISPATCH_LOG) > 100:
            del _DISPATCH_LOG[:len(_DISPATCH_LOG) - 100]
    except Exception:
        pass
    try:
        handler = {
            # Calendar / Gmail
            "calendar_list_events": _calendar_list,
            "calendar_create_event": _calendar_create,
            "gmail_search_threads": _gmail_search,
            "gmail_create_draft": _gmail_draft,
            # Perplexity — REST (API key) and Computer MCP (subscription OAuth)
            "perplexity_ask": _perplexity_ask,
            "perplexity_search": _perplexity_ask,          # same brain, keyless first
            "perplexity_research": _perplexity_ask,
            "perplexity_computer_task": _pplx_computer,
            "instagram_profile": _instagram_profile,
            "stock_market": _stock_market,
            "news_now": _news_now,
            "sports_scores": _sports_scores,
            "shop_search": _shop_search,
            "mac_control": _mac_control,
            # Browser
            "playwright_browse": _playwright_browse,       # 🧪 needs node
            # WhatsApp (local sqlite bridge)
            "whatsapp_list_recent_chats": _wa_recent_chats,
            "whatsapp_search_messages": _wa_search,
            "whatsapp_send_message": _wa_send,             # ⚠️ Royalguard hold
            # Revenue (Stripe)
            "revenue_overview": _stripe_overview,
            # Meetings (Calendar-backed; Zoom via its MCP when set up)
            "meetings_list_upcoming": _meetings_upcoming,
            # YouTube (channel + analytics)
            "youtube_channel_stats": _youtube_channel_stats,
            "youtube_analytics": _youtube_analytics,
        }[name]
    except KeyError:
        return json.dumps({"error": f"unknown tool {name}"})
    import time as _t
    screen = _is_screen_tool(name, args)
    _ACTIVE.update({"tool": name, "started": _t.time()})
    _ACTIVE["n"] += 1
    _ACTIVE["screen"] += 1 if screen else 0
    out = None
    try:
        out = handler(**args)
        return json.dumps(out)
    except Exception as e:
        out = {"error": f"{e.__class__.__name__}: {e}"}
        return json.dumps(out)
    finally:
        _ACTIVE["n"] -= 1
        _ACTIVE["screen"] -= 1 if screen else 0
        if isinstance(out, dict) and out.get("error"):
            _ACTIVE["last_error"] = f"{name}: {str(out['error'])[:180]}"


# ------------------------------------------------- Perplexity (dual path) ----
_pplx_blocked_until = 0.0   # epoch until which the plan-blocked MCP is skipped
def _perplexity_ask(question: str = "", research: bool = False, task: str | None = None) -> dict:
    """Web Q&A chain, cheapest first:
    1. Perplexity Computer MCP (subscription OAuth token)
    2. REST Sonar API (PERPLEXITY_API_KEY + credits)
    3. Gemini + Google Search grounding (FREE, existing key)   <- always-on scout
    4. DuckDuckGo HTML (free, no key, no quota)
    """
    q = task or question
    if not q:
        return {"error": "empty question"}
    global _pplx_blocked_until
    import time as _t
    # plan-blocked verdict cached for 30 min — a dead path must not tax every query
    if _t.time() < _pplx_blocked_until:
        last_mcp_err = "insufficient_credits (cached — skipping MCP)"
    elif perplexity_computer.authorized():
        try:
            # new questions must start a thread -> call_perplexity_computer
            # (answer_question only works inside an existing thread_id)
            out = perplexity_computer.call_tool("call_perplexity_computer",
                                                {"message": q})
            if not out.get("error") and "insufficient_credits" not in out.get("output", ""):
                return out
            _pplx_blocked_until = _t.time() + 1800   # 30 min skip for a dead path
            last_mcp_err = out.get("error") or "insufficient_credits (plan)"
        except Exception as e:
            last_mcp_err = str(e)
    else:
        last_mcp_err = "not authorized (python -m dante.perplexity_computer)"
    # REST fallback
    api_key = os.environ.get("PERPLEXITY_API_KEY")
    if api_key:
        model = "sonar-deep-research" if research else "sonar"
        r = requests.post(
            "https://api.perplexity.ai/chat/completions",
            headers={"Authorization": f"Bearer {api_key}"},
            json={"model": model, "messages": [{"role": "user", "content": q}]},
            timeout=120,
        )
        r.raise_for_status()
        data = r.json()
        return {"answer": data["choices"][0]["message"]["content"],
                "citations": data.get("citations", [])[:5]}
    # FREE fallback: Gemini with the real Google Search tool grounded in
    try:
        return _gemini_web(q)
    except Exception as e:
        gemini_err = f"{e.__class__.__name__}: {e}"
    # FREE fallback 2: DuckDuckGo HTML — no key, no quota, no account
    try:
        return _ddg_web(q)
    except Exception as e:
        ddg_err = f"{e.__class__.__name__}: {e}"
    return {"error": f"web search unavailable — Perplexity MCP: {last_mcp_err} | "
                     f"REST: no PERPLEXITY_API_KEY | Gemini grounding: {gemini_err} | "
                     f"DuckDuckGo: {ddg_err}"}


def _ddg_web(question: str) -> dict:
    """DuckDuckGo HTML search — completely free, no key, no quota."""
    r = requests.post("https://html.duckduckgo.com/html/",
                      data={"q": question}, timeout=30,
                      headers={"User-Agent": "Mozilla/5.0 (Macintosh)"})
    r.raise_for_status()
    items = re.findall(
        r'class="result__a"[^>]*href="([^"]+)"[^>]*>(.*?)</a>', r.text)[:8]
    snips = re.findall(r'class="result__snippet"[^>]*>(.*?)</a>', r.text)[:8]
    if not items:
        raise RuntimeError("no results parsed")
    import html as _h
    out = []
    for i, (url, title) in enumerate(items):
        if "uddg=" in url:
            url = urllib.parse.unquote(
                url.split("uddg=")[1].split("&")[0])
        s = _h.unescape(re.sub(r"<[^>]+>", "", snips[i])) if i < len(snips) else ""
        out.append(f"- {re.sub('<[^>]+>', '', title)}: {s} ({url})")
    return {"answer": "\n".join(out), "engine": "duckduckgo — free, no key"}


def _gemini_web(question: str) -> dict:
    """FREE Perplexity alternative: Gemini + Google Search grounding.
    Uses GEMINI_API_KEY, free tier, returns cited answer."""
    from .state import load_config
    cfg = load_config()["brain"]
    model = cfg.get("gemini_fast_model", "gemini-2.0-flash")
    key = os.environ.get("GEMINI_API_KEY")
    if not key:
        raise RuntimeError("no GEMINI_API_KEY")
    r = requests.post(
        f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
        params={"key": key},
        json={"contents": [{"parts": [{"text": question}]}],
              "tools": [{"google_search": {}}]},
        timeout=120,
    )
    r.raise_for_status()
    data = r.json()
    parts = (data.get("candidates") or [{}])[0].get("content", {}).get("parts", [])
    answer = " ".join(p.get("text", "") for p in parts).strip()
    if not answer:
        raise RuntimeError("empty grounding response")
    # citations live in groundingMetadata -> groundingChunks
    chunks = ((data.get("candidates") or [{}])[0].get("groundingMetadata", {})
              .get("groundingChunks", []))
    cites = [c.get("web", {}).get("uri", "") for c in chunks if c.get("web")]
    return {"answer": answer, "citations": cites[:5], "engine": f"gemini-google-search ({model}) — free"}


def _pplx_computer(task: str) -> dict:
    """Perplexity Computer — cloud browser agent. Slow (can take minutes)."""
    if not perplexity_computer.authorized():
        raise RuntimeError("Perplexity Computer not authorized — run: "
                           "python -m dante.perplexity_computer")
    return perplexity_computer.call_tool("call_perplexity_computer", {"message": task})


# ---------------------------------------------------- Instagram (public) ------
def _instagram_profile(handle: str) -> dict:
    """Public IG stats from the page's meta description — no login, no API.
    Fallback: Playwright renders the page when the plain GET is blocked."""
    h = (handle or "").strip().lstrip("@")
    if not h:
        return {"error": "empty handle"}
    ua = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36"}
    try:
        r = requests.get(f"https://www.instagram.com/{h}/", headers=ua, timeout=30)
        m = (re.search(r'<meta[^>]+name="description"[^>]+content="([^"]*)"', r.text)
             or re.search(r'<meta[^>]+content="([^"]*)"[^>]+name="description"',
                          r.text))
        if m:
            return {"handle": h, "public_stats": m.group(1)[:300]}
    except Exception:
        pass
    # fallback: real browser render
    page = _playwright_browse(f"https://www.instagram.com/{h}/")
    if "error" in page:
        return {"error": f"couldn't read public profile for @{h}: {page['error']}"}
    blob = page.get("text", "") + " " + page.get("page", "")
    nums = re.search(r"([\d,.]+[KMk]?)\s*[Ff]ollowers\D+?([\d,.]+[KMk]?)\s*"
                     r"[Ff]ollowing\D+?([\d,.]+[KMk]?)\s*[Pp]osts", blob, re.S)
    if nums:
        return {"handle": h, "followers": nums.group(1),
                "following": nums.group(2), "posts": nums.group(3)}
    return {"handle": h, "public_stats": blob[:600]}


# --------------------------------------------- YouTube (channel + analytics) --


# ----------------------------------------------- Google (real OAuth APIs) ----
def _google_creds():
    from dante import google_auth
    return google_auth.creds()


def _gsvc(api: str, version: str):
    """Authorized Google API service handle, e.g. _gsvc('calendar','v3')."""
    from googleapiclient.discovery import build
    return build(api, version, credentials=_google_creds(),
                 cache_discovery=False)


def _calendar_list(date: str | None = None, limit: int = 8) -> dict:
    import datetime as dt

    svc = _gsvc("calendar", "v3")
    if date:
        day = dt.datetime.strptime(date, "%Y-%m-%d")
        tmin, tmax = day.isoformat() + "Z", (day + dt.timedelta(days=1)).isoformat() + "Z"
    else:
        tmin, tmax = (dt.datetime.utcnow().isoformat() + "Z"), None
    evs = svc.events().list(calendarId="primary", timeMin=tmin, timeMax=tmax,
                            singleEvents=True, orderBy="startTime",
                            maxResults=limit).execute().get("items", [])
    return {"events": [{
        "when": (e.get("start", {}).get("dateTime")
                 or e.get("start", {}).get("date", "?")),
        "title": e.get("summary", "(no title)"),
        "where": e.get("location", "") or None,
    } for e in evs] or "no events found"}


def _calendar_create(title: str, date: str, start_time: str,
                     duration_minutes: int = 30) -> dict:
    import datetime as dt
    start = dt.datetime.strptime(f"{date} {start_time}", "%Y-%m-%d %H:%M")
    end = start + dt.timedelta(minutes=duration_minutes)
    ev = {"summary": title,
          "start": {"dateTime": start.isoformat(), "timeZone": "local"},
          "end": {"dateTime": end.isoformat(), "timeZone": "local"}}
    made = _gsvc("calendar", "v3").events().insert(
        calendarId="primary", body=ev).execute()
    return {"created": made.get("htmlLink", title),
            "when": f"{date} {start_time}"}


def _gmail_search(query: str = "is:unread", limit: int = 5) -> dict:
    svc = _gsvc("gmail", "v1")
    ids = svc.users().threads().list(userId="me", q=query,
                                     maxResults=limit).execute().get("threads", [])
    out = []
    for t in ids:
        full = svc.users().threads().get(userId="me", id=t["id"],
                                         format="metadata").execute()
        last = full.get("messages", [{}])[-1]
        hdr = {h["name"]: h["value"] for h in
               last.get("payload", {}).get("headers", [])}
        out.append({"from": hdr.get("From", "?"), "subject": hdr.get("Subject", "?"),
                    "date": hdr.get("Date", "?")})
    return {"threads": out or "no matching mail"}


def _gmail_draft(to: str, subject: str, body: str) -> dict:
    import base64
    from email.message import EmailMessage

    msg = EmailMessage()
    msg["To"], msg["Subject"] = to, subject
    msg.set_content(body)
    raw = base64.urlsafe_b64encode(msg.as_bytes()).decode()
    d = _gsvc("gmail", "v1").users().drafts().create(
        userId="me", body={"message": {"raw": raw}}).execute()
    return {"draft_created": d.get("id"), "to": to, "subject": subject}


# --------------------------------------------- YouTube (channel + analytics) --
# ------------------------------------------------- Shopping (self-acting) ----
def _shop_search(url: str, query: str = "", min_price: float = 0.0,
                 max_price: float = 0.0) -> dict:
    """Self-acting shopping: store -> own search -> scrape names+prices ->
    filter range. The user never has to say 'what to click'."""
    base = (url or "").strip()
    if not base.startswith("http"):
        return {"error": "need a store URL"}
    page_url = base
    if query.strip():
        # most stores accept /search?q= or ?q= — try the path form first
        page_url = f"{base.rstrip('/')}/search?q={query.replace(' ', '+')}"
        probe = _playwright_browse(page_url)
        txt = probe.get("text", "") + probe.get("page", "")
        # looks like an empty/404 search? fall back to the storefront itself
        if len(re.findall(r"[£$€₹]\s?\d", txt)) < 2:
            page_url = base
    browse = _playwright_browse(page_url, text_limit=8000)
    if "error" in browse:
        return {"error": browse["error"]}
    blob = browse.get("text", "") + " " + browse.get("page", "")

    # product-ish lines: a price line, with the line above it as the name
    lines = [l.strip() for l in re.split(r"\n|\\n", blob) if l.strip()]
    products, cur = [], {"£": "GBP", "$": "USD", "€": "EUR", "₹": "INR"}
    for i, l in enumerate(lines):
        pm = re.match(r"^([£$€₹])\s?([\d,]+(?:\.\d{1,2})?)$", l)
        if pm and i > 0 and not re.search(r"^[\d,]+$", lines[i - 1]):
            p = float(pm.group(2).replace(",", ""))
            if p <= 0 or len(lines[i - 1]) < 3:
                continue
            if (min_price and p < min_price) or (max_price and p > max_price):
                continue
            products.append({"name": lines[i - 1][:80], "price": p,
                             "currency": cur[pm.group(1)]})
    seen, uniq = set(), []
    for pr in products:
        key = (pr["name"].lower(), pr["price"])
        if key not in seen:
            seen.add(key)
            uniq.append(pr)
    return {"store": base, "search": page_url, "query": query,
            "range": [min_price, max_price], "found": len(uniq),
            "products": uniq[:8] or "(none matched the price range)"}


# ------------------------------------------------- Mac control (gated) -------
_SHELL_ALLOW = re.compile(
    r"^(ls|cat|head|tail|uptime|whoami|sw_vers|df|du|ps|top -l 1|system_profiler|"
    r"pmset -g|netstat|ifconfig|mdfind|date|hostinfo)\b")
# memory.key/db = the SQLCipher key+data (deny together = keep encryption);
# `ps <flags with e>` = ps eww / auxeww dump the process ENVIRONMENT (API keys)
_SHELL_DENY = re.compile(
    r"\.ssh|\.env|token|passwd|history|credentials|secret|\.dante|whatsapp\.db|"
    r"memory\.(key|db)|(^|\s)ps\s+\S*e",
    re.I)


def _mac_control(action: str = "", arg: str = "") -> dict:
    """Hands on the master's Mac. Explicit verbs only; destructive = refused."""
    import shlex
    a = (action or "").lower().strip()
    if a == "open_app":
        if not re.fullmatch(r"[A-Za-z0-9 .]{1,30}", arg or ""):
            return {"error": "bad app name"}
        if re.search(r"\bdante (os|hud)\b|hud\b", arg, re.I):
            subprocess.run(["open", "http://localhost:8765/hud/"], timeout=20)
            return {"action": "open_app", "app": "Dante OS (HUD)"}
        subprocess.run(["open", "-a", arg], timeout=20,
                       capture_output=True, text=True)
        return {"action": "open_app", "app": arg}
    if a == "screenshot":
        p = Path.home() / "dante-agent" / "hud" / "sparks" / "mac.png"
        subprocess.run(["screencapture", "-x", str(p)], timeout=20)
        return {"action": "screenshot", "live": f"sparks/{p.name}",
                "note": "what the master's screen shows right now"}
    if a == "say":
        if not re.fullmatch(r"[A-Za-z0-9 .,!?'\-]{1,200}", arg or ""):
            return {"error": "bad text"}
        subprocess.run(["say", arg], timeout=120)
        return {"action": "say"}
    if a == "volume":
        try:
            v = int(arg or 50)
        except ValueError:
            return {"error": "volume must be 0-100"}
        if not 0 <= v <= 100:
            return {"error": "volume must be 0-100"}
        subprocess.run(["osascript", "-e", f"set volume output volume {v}"],
                       timeout=15)
        return {"action": "volume", "value": v}
    if a == "shell":
        cmd = (arg or "").strip()
        # no shell=True anywhere — shlex only, so `; rm` can never spawn
        if not _SHELL_ALLOW.match(cmd):
            return {"error": "not allowlisted (read-only inspection only) — "
                              "the master can extend the list in mcp_tools.py"}
        if _SHELL_DENY.search(cmd):
            return {"error": "denied: command touches secrets/private data"}
        r = subprocess.run(shlex.split(cmd), capture_output=True,
                           text=True, timeout=30)
        return {"action": "shell", "cmd": cmd,
                "output": (r.stdout or r.stderr)[:2000]}
    return {"error": f"unknown action {action!r} — use open_app|screenshot|say|volume|shell"}


# ----------------------------------------------- Stocks (free, Yahoo) ---------
_STOCKS = {
    "US (S&P 500)": "^GSPC",
    "UK (FTSE 100)": "^FTSE",
    "India (Nifty 50)": "^NSEI",
    "Japan (Nikkei 225)": "^N225",
}
# user-named countries -> index symbol (secondary countries: add lines here)
_COUNTRY_INDEX = {
    "india": "^NSEI", "indian": "^NSEI",
    "usa": "^GSPC", "america": "^GSPC", "american": "^GSPC",
    "uk": "^FTSE", "britain": "^FTSE", "british": "^FTSE",
    "japan": "^N225", "japanese": "^N225",
    "germany": "^GDAXI", "hong kong": "^HSI",
    "korea": "^KS11", "france": "^FCHI",
    "australia": "^AXJO", "canada": "^GSPTSE",
    # ISO region codes (macOS locale gives these)
    "gb": "^FTSE", "in": "^NSEI", "us": "^GSPC", "jp": "^N225", "de": "^GDAXI",
    "hk": "^HSI", "kr": "^KS11", "fr": "^FCHI", "au": "^AXJO", "ca": "^GSPTSE",
}


def _home_country() -> str:
    """The master's own country — macOS region setting, then LANG env."""
    for cmd in (["defaults", "read", "-g", "AppleLocale"], ["printenv", "LANG"]):
        try:
            out = subprocess.run(cmd, capture_output=True, text=True,
                                 timeout=5).stdout
            m = re.search(r"_([A-Z]{2})\b", out)
            if m:
                return m.group(1)
        except Exception:
            pass
    return "US"
_SPARK_DIR = Path.home() / "dante-agent" / "hud" / "sparks"


def _sparkline(symbol: str, closes: list) -> str:
    """PIL sparkline PNG (Dante red on dark) -> relative HUD path."""
    from PIL import Image, ImageDraw
    out = _SPARK_DIR / f"{symbol.replace('^', '').lower()}.png"
    out.parent.mkdir(parents=True, exist_ok=True)
    w, h, pad = 240, 60, 4
    lo, hi = min(closes), max(closes)
    span = (hi - lo) or 1.0
    pts = [(pad + i * (w - 2 * pad) / max(len(closes) - 1, 1),
            h - pad - (c - lo) * (h - 2 * pad) / span)
           for i, c in enumerate(closes)]
    img = Image.new("RGB", (w, h), (16, 16, 16))
    ImageDraw.Draw(img).line(pts, fill=(220, 60, 60), width=2)
    img.save(out)
    return f"sparks/{out.name}"


def _yahoo_news(query: str, n: int = 4) -> list:
    """Yahoo's keyless news feed for a symbol/name — Stocks-app style."""
    import datetime
    try:
        r = requests.get("https://query1.finance.yahoo.com/v1/finance/search",
                         params={"q": query, "quotesCount": 0, "newsCount": n},
                         headers={"User-Agent": "Mozilla/5.0"}, timeout=20)
        items = r.json().get("news") or []
        out = []
        for i in items[:n]:
            ts = i.get("providerPublishTime")
            when = ""
            if ts:
                dt = datetime.datetime.fromtimestamp(ts)
                mins = int((datetime.datetime.now() - dt).total_seconds() / 60)
                when = ("just now" if mins < 60 else
                        f"{mins // 60}h ago" if mins < 1440 else
                        f"{mins // 1440}d ago")
            out.append({"title": i.get("title", "")[:140],
                        "publisher": i.get("publisher", ""),
                        "when": when})
        return out
    except Exception:
        return []


_SPORT_LEAGUES = {
    "cricket": "cricket", "ipl": "cricket", "t20": "cricket",
    "nba": "basketball/nba", "nfl": "football/nfl",
    "football": "soccer/eng.1", "soccer": "soccer/eng.1",
    "epl": "soccer/eng.1", "premier league": "soccer/eng.1",
    "la liga": "soccer/esp.1", "champions league": "soccer/uefa.champions",
    # F1 — ESPN's racing scoreboard is the current season's race weekend
    "f1": "racing/f1", "formula 1": "racing/f1", "formula one": "racing/f1",
    "grand prix": "racing/f1",
}


def _sports_scores(league: str = "cricket") -> dict:
    """Live scores, ESPN's keyless scoreboard API — same zero-cost pattern as stocks."""
    key = (league or "cricket").lower().strip()
    path = _SPORT_LEAGUES.get(key) or next(
        (v for k, v in _SPORT_LEAGUES.items() if k in key), "cricket")
    try:
        r = requests.get(
            f"http://site.api.espn.com/apis/site/v2/sports/{path}/scoreboard",
            timeout=20)
        evs = r.json().get("events") or []
        if path == "racing/f1":
            races = []
            for e in evs[:3]:
                comp = (e.get("competitions") or [{}])[0]
                ranked = sorted((c for c in (comp.get("competitors") or [])
                                 if c.get("order")),
                                key=lambda c: c.get("order"))
                st = e.get("status", {}).get("type", {})
                races.append({
                    "race": e.get("name", "?"),
                    "date": (e.get("date") or "")[:10],
                    "state": st.get("shortDetail") or st.get("description", ""),
                    "podium": [c.get("athlete", {}).get("displayName", "?")
                               for c in ranked[:3]],
                })
            season = str(((evs[0].get("season") or {}).get("year"))
                         if evs else "") or ""
            return {"league": "f1", "season": season, "count": len(races),
                    "races": races, "source": "ESPN live scoreboard",
                    "note": "" if races else "no F1 race in the current window"}
        games = []
        for e in evs[:8]:
            sides = [(t.get("team", {}).get("displayName", "?"), t.get("score"))
                     for t in ((e.get("competitions") or [{}])[0].get("competitors") or [])]
            if not sides:
                continue
            st = e.get("status", {}).get("type", {})
            games.append({"match": " vs ".join(
                f"{n} {s}".strip() if s else n for n, s in sides),
                "date": (e.get("date") or "")[:10],
                "state": st.get("shortDetail") or st.get("description", "")})
        return {"league": key, "count": len(games), "games": games,
                "source": "ESPN live scoreboard",
                "note": "" if games else "no matches scheduled right now"}
    except Exception as e:
        return {"error": f"{e.__class__.__name__}: {e}", "games": []}


# top sources, direct RSS, keyless — Guardian/AP block bots, Reuters killed RSS
_NEWS_FEEDS = [
    ("BBC", "https://feeds.bbci.co.uk/news/world/rss.xml"),
    ("NPR", "https://feeds.npr.org/1001/rss.xml"),
    ("Al Jazeera", "https://www.aljazeera.com/xml/rss/all.xml"),
    ("DW", "https://rss.dw.com/rdf/rss-en-all"),
    ("France 24", "https://www.france24.com/en/rss"),
    ("The Verge", "https://www.theverge.com/rss/index.xml"),
    ("Hacker News", "https://hnrss.org/frontpage"),
]


def _ago(pub: str) -> str:
    """'3h ago' from an RSS date; '' when unreadable. Never raises
    (the old inline version always returned '' — datetime.UTC is 3.11+)."""
    import datetime
    try:
        p = (pub or "").strip()
        try:
            # RFC822 pubDate — RSS dates are GMT, and strptime won't set tz
            dt = datetime.datetime.strptime(
                p, "%a, %d %b %Y %H:%M:%S %Z").replace(
                    tzinfo=datetime.timezone.utc)
        except ValueError:
            dt = datetime.datetime.strptime(p, "%Y-%m-%dT%H:%M:%S%z")  # dc:date
        mins = int((datetime.datetime.now(datetime.timezone.utc)
                    - dt).total_seconds() / 60)
        return ("just now" if mins < 60 else
                f"{mins // 60}h ago" if mins < 1440 else
                f"{mins // 1440}d ago")
    except Exception:
        return ""


def _rss_feed(name: str, url: str, n: int = 2) -> list[dict]:
    """Top `n` headlines straight from one source's feed. Namespaces are
    stripped first so RSS1.0/RDF feeds (DW) parse with the same code."""
    import xml.etree.ElementTree as ET
    r = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=8)
    root = ET.fromstring(r.content)
    for el in root.iter():
        if isinstance(el.tag, str) and "}" in el.tag:
            el.tag = el.tag.split("}", 1)[1]
    out = []
    for item in root.iter("item"):
        if len(out) >= n:
            break
        title = (item.findtext("title") or "").strip()[:160]
        if not title:
            continue
        out.append({"title": title, "publisher": name,
                    "when": _ago(item.findtext("pubDate")
                                 or item.findtext("date"))})
    return out


def _safe_feed(feed: tuple) -> list[dict]:
    try:
        return _rss_feed(feed[0], feed[1], 2)
    except Exception:
        return []                      # one dead feed must not sink the merge


def _google_news(topic: str, n: int) -> dict:
    """Google News RSS — topic search, or the fallback when every direct
    feed is down (keyless)."""
    import xml.etree.ElementTree as ET
    url = "https://news.google.com/rss"
    if topic:
        url += "/search?q=" + urllib.parse.quote(topic) + "&hl=en-US&gl=US&ceid=US:en"
    r = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=20)
    root = ET.fromstring(r.content)
    out = []
    for item in root.iter("item"):
        if len(out) >= n:
            break
        title = (item.findtext("title") or "")[:160]
        if not title:
            continue
        src_el = item.find("source")
        out.append({"title": title,
                    "publisher": src_el.text if src_el is not None else "",
                    "when": _ago(item.findtext("pubDate"))})
    return {"topic": topic or "top stories", "count": len(out), "headlines": out}


def _news_now(topic: str = "", source: str = "", n: int = 6) -> dict:
    """Daily news, keyless. No args = fresh headlines spread across the top
    sources; topic = Google News search; source = just that one feed."""
    t, s = (topic or "").strip(), (source or "").strip().lower()
    try:
        if t:
            return _google_news(t, n)
        if s:
            for name, url in _NEWS_FEEDS:
                if s in name.lower():
                    heads = _rss_feed(name, url, n)
                    return {"topic": name, "count": len(heads),
                            "headlines": heads}
            return {"error": f"unknown source '{source}'",
                    "sources": [f for f, _ in _NEWS_FEEDS], "headlines": []}
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=len(_NEWS_FEEDS)) as pool:
            per = list(pool.map(_safe_feed, _NEWS_FEEDS))
        out, seen = [], set()           # round-robin: a spread of sources
        for i in range(2):
            for heads in per:
                if (i < len(heads) and len(out) < n
                        and heads[i]["title"] not in seen):
                    seen.add(heads[i]["title"])
                    out.append(heads[i])
        if not out:                     # every feed down -> aggregator
            return _google_news("", n)
        return {"topic": "top stories", "count": len(out), "headlines": out}
    except Exception as e:
        return {"error": f"{e.__class__.__name__}: {e}", "headlines": []}


def _stock_market(indices: str = "major", company: str = "") -> dict:
    """Free quotes via Yahoo's keyless chart API. Live price + 5d trend.
    company: a company NAME (e.g. 'apple') — auto-resolved to a symbol."""
    import time as _t
    syms = (list(_STOCKS.values()) if (indices or "major").lower() == "major"
            else [s.strip() for s in indices.split(",") if s.strip()])
    # a named country narrows the board to that one market
    if indices and indices.lower() in _COUNTRY_INDEX:
        syms = [_COUNTRY_INDEX[indices.lower()]]
    # home market first in the default board
    home = _home_country()
    home_sym = _COUNTRY_INDEX.get(home.lower())
    if (indices or "major").lower() == "major" and home_sym and home_sym in syms:
        syms = [home_sym] + [s for s in syms if s != home_sym]
    out = {}
    # company name -> symbol via Yahoo's keyless search endpoint
    if company.strip():
        try:
            s = requests.get("https://query1.finance.yahoo.com/v1/finance/search",
                             params={"q": company.strip(), "quotesCount": 1,
                                     "newsCount": 0},
                             headers={"User-Agent": "Mozilla/5.0"}, timeout=20)
            q = (s.json().get("quotes") or [{}])[0]
            if q.get("symbol"):
                syms = [q["symbol"]] + syms[:0]
                out["_resolved"] = {"name": company.strip(),
                                    "symbol": q["symbol"],
                                    "exchange": q.get("exchDisp", "")}
            else:
                out["_resolved"] = {"error": f"no symbol found for '{company}'"}
        except Exception as e:
            out["_resolved"] = {"error": f"{e.__class__.__name__}: {e}"}
    for s in syms:
        try:
            r = requests.get(f"https://query1.finance.yahoo.com/v8/finance/chart/{s}",
                             params={"range": "5d", "interval": "1d"},
                             headers={"User-Agent": "Mozilla/5.0"}, timeout=20)
            res = r.json()["chart"]["result"][0]
            meta = res["meta"]
            closes = [c for c in res["indicators"]["quote"][0]["close"] if c]
            live = meta.get("regularMarketPrice", closes[-1])
            prev = meta.get("previousClose") or meta.get("chartPreviousClose") \
                or (closes[-2] if len(closes) > 1 else closes[-1])
            out[s] = {
                "name": meta.get("shortName", s),
                "last": round(live, 2),
                "day_change_pct": round((live / prev - 1) * 100, 2),
                "trend_5d_pct": round((live / closes[0] - 1) * 100, 2),
                "market_state": meta.get("marketState", ""),   # OPEN / CLOSED
                "graph": _sparkline(s, closes + ([live] if live not in closes else [])),
                "news": _yahoo_news(meta.get("shortName") or s),
            }
            _t.sleep(0.3)                       # be polite to the free endpoint
        except Exception as e:
            out[s] = {"error": f"{e.__class__.__name__}: {e}"}
    return out


def _youtube_channel_stats() -> dict:
    svc = _gsvc("youtube", "v3")
    mine = svc.channels().list(part="snippet,statistics",
                               mine=True).execute().get("items", [])
    if not mine:
        return {"error": "no channel found on this Google account"}
    c = mine[0]
    s = c.get("statistics", {})
    return {"channel": c["snippet"]["title"],
            "subscribers": s.get("subscriberCount"),
            "total_views": s.get("viewCount"),
            "videos": s.get("videoCount")}


def _youtube_analytics(days: int = 28) -> dict:
    import datetime as dt
    svc = _gsvc("youtubeanalytics", "v2")
    end, start = dt.date.today(), dt.date.today() - dt.timedelta(days=days)
    metrics = "views,estimatedMinutesWatched,averageViewDuration,subscribersGained"
    r = svc.reports().query(ids="channel==MINE", startDate=str(start),
                            endDate=str(end), metrics=metrics).execute()
    cols = [c["name"] for c in r.get("columnHeaders", [])]
    rows = r.get("rows", [])
    if not rows:
        return {"report": f"no data for last {days} days"}
    data = dict(zip(cols, rows[0]))
    return {"period": f"{start} -> {end}", **data}


# ---------------------------------------------------- Playwright MCP (npx) ---
def _playwright_browse(url: str, text_limit: int = 3000) -> dict:
    """Full stdio MCP session: initialize -> navigate -> evaluate -> screenshot.
    One headless browser per call (simple, stateless). Diagnostics are kept:
    a dead session returns its stderr tail instead of a bare timeout."""
    import base64
    import queue
    import threading
    import time

    try:
        # launchd's PATH lacks /usr/local/bin — resolve the absolute path
        npx = shutil.which("npx") or "/usr/local/bin/npx"
        # --browser chrome: drive the user's real Chrome (logins/cookies work)
        # instead of the bundled anonymous Chromium. Persistent profile dir:
        # one-time logins (e.g. Instagram) survive across calls and restarts.
        pw_profile = str(Path.home() / ".dante" / "chrome-profile")
        Path(pw_profile).mkdir(parents=True, exist_ok=True)
        cmd = [npx, "-y", "@playwright/mcp@latest", "--browser", "chrome"]
        if not os.environ.get("DANTE_BROWSER_HEADED"):
            cmd += ["--user-data-dir", pw_profile, "--headless"]
        errlog = Path.home() / "dante-agent" / "logs" / "playwright_mcp.log"
        errlog.parent.mkdir(parents=True, exist_ok=True)
        errf = open(errlog, "w")
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=errf, text=True, bufsize=1)
    except FileNotFoundError:
        raise RuntimeError("node/npx not found — brew install node")

    # read stdout on a thread so recv() can honour its timeout (readline blocks)
    q: queue.Queue = queue.Queue()

    def _pump():
        for line in proc.stdout:
            q.put(line)

    threading.Thread(target=_pump, daemon=True).start()

    def send(obj):
        proc.stdin.write(json.dumps(obj) + "\n")
        proc.stdin.flush()

    def recv(want_id, timeout=90):
        t0 = time.time()
        while True:
            left = timeout - (time.time() - t0)
            if left <= 0:
                return None
            try:
                line = q.get(timeout=min(1.0, left))
            except queue.Empty:
                continue
            try:
                msg = json.loads(line)
            except Exception:
                continue            # npx banner / non-JSON chatter
            if msg.get("id") == want_id:
                return msg

    def diag(what, detail=""):
        """Honest failure: name the step and attach the MCP stderr tail."""
        try:
            errf.flush()
            tail = errlog.read_text()[-800:].strip()
        except Exception:
            tail = ""
        return {"error": f"browser {what} failed" + (f" — {detail}" if detail else ""),
                "stderr": tail,
                "hint": "see logs/playwright_mcp.log (node/npx + Chrome must work)"}

    def tool_error(resp):
        """MCP reports tool failures inside result.isError — don't swallow them."""
        r = (resp or {}).get("result") or {}
        if not r.get("isError"):
            return ""
        return " ".join(c.get("text", "") for c in r.get("content", [])
                        if c.get("type") == "text")[:300]

    try:
        send({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
            "protocolVersion": "2025-03-26", "capabilities": {},
            "clientInfo": {"name": "dante", "version": "1.0"}}})
        if not recv(1, 60):
            return diag("initialize", "MCP did not answer")
        send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        send({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {
            "name": "browser_navigate", "arguments": {"url": url}}})
        nav = recv(2, 75)
        if not nav:
            return diag("navigation", f"no response for {url}")
        nav_err = tool_error(nav)
        if nav_err:
            return diag("navigation", nav_err)
        content = nav.get("result", {}).get("content", [])
        text = "\n".join(c.get("text", "") for c in content
                         if c.get("type") == "text")
        # navigate's snapshot is a FILE link — pull the rendered text ourselves
        send({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {
            "name": "browser_evaluate", "arguments": {
                "function": f"() => document.body.innerText.slice(0, {text_limit})"}}})
        ev = recv(3, 45)
        body = ""
        if ev:
            for c in ev.get("result", {}).get("content", []):
                if c.get("type") == "text":
                    body += c.get("text", "")
        # live screen: capture what the browser sees, for the HUD
        send({"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {
            "name": "browser_take_screenshot", "arguments": {}}})
        shot = recv(4, 45)
        live, shot_err = "", tool_error(shot)
        if shot and not shot_err:
            for c in shot.get("result", {}).get("content", []):
                if c.get("type") == "image" and c.get("data"):
                    sp = _SPARK_DIR / "live.png"
                    sp.parent.mkdir(parents=True, exist_ok=True)
                    sp.write_bytes(base64.b64decode(c["data"]))
                    live = f"sparks/{sp.name}"
        elif not shot:
            shot_err = "no response from browser_take_screenshot"
        out = {"url": url, "page": text[:4000], "text": body[:text_limit],
               "live": live}
        if not live:                # honest: text worked, the shot did not
            out["live_error"] = shot_err or "screenshot returned no image data"
        return out
    finally:
        if os.environ.get("DANTE_BROWSER_HEADED"):
            time.sleep(int(os.environ.get("DANTE_BROWSER_LINGER", "8")))
        try:
            proc.terminate()
            proc.wait(timeout=5)
        except Exception:
            pass
        try:
            errf.close()
        except Exception:
            pass


# ---------------------------------------------- WhatsApp (local bridge) ------
# Runs 100% locally: lharries/whatsapp-mcp (Go bridge + Python MCP over stdio).
# Message history lives in ~/whatsapp-mcp/whatsapp-bridge/store/whatsapp.db
# Royalguard note: sending is a WRITE — the brain may only draft/present it
# unless the user explicitly said "send it".
_WA_BASE = Path.home() / "whatsapp-mcp"


_WA_BASE = Path.home() / "whatsapp-mcp"


def _wa_lib():
    """Direct import of lharries' SQLite reader — the stdio-MCP hop via uv
    was slow and hung on this box; the DB here is read-only, sends go via
    the bridge REST (:8080/api/send) with Royalguard still holding the gate."""
    import importlib.util
    if not (_WA_BASE / "whatsapp-mcp-server" / "whatsapp.py").exists():
        raise RuntimeError(
            "whatsapp-mcp not installed — run ./setup_mcps.sh once (clone + QR scan)")
    if not getattr(_wa_lib, "_m", None):
        import sys
        d = str(_WA_BASE / "whatsapp-mcp-server")
        if d not in sys.path:
            sys.path.insert(0, d)       # whatsapp.py imports `audio` from its own dir
        spec = importlib.util.spec_from_file_location(
            "wa_whatsapp", _WA_BASE / "whatsapp-mcp-server" / "whatsapp.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        _wa_lib._m = mod
    return _wa_lib._m


def _wa_serialize(items):
    import dataclasses
    out = []
    for it in items:
        d = dataclasses.asdict(it) if dataclasses.is_dataclass(it) and not isinstance(it, type) \
            else (it if isinstance(it, dict) else None)
        if d is None:
            out.append(str(it)); continue
        for k, v in d.items():                       # datetime -> ISO, else json dies
            if hasattr(v, "isoformat"):
                d[k] = v.isoformat()
        out.append(d)
    return out


def _wa_recent_chats() -> dict:
    return {"result": _wa_serialize(_wa_lib().list_chats(limit=15))}


def _wa_search(query: str, chat_id: str | None = None) -> dict:
    return {"result": _wa_serialize(_wa_lib().list_messages(
        query=query, chat_jid=chat_id, limit=20, include_context=False))}


def _wa_send(recipient: str, message: str) -> dict:
    # Royalguard: reads the pending-approval flag before a real send
    if os.environ.get("ROYALGUARD_APPROVED") != "1":
        return {"status": "HELD", "message": "Royalguard: send held for approval.",
                "draft": {"to": recipient, "msg": message},
                "note": "say 'send it' to approve, or set ROYALGUARD_APPROVED=1"}
    r = requests.post("http://localhost:8080/api/send",
                      json={"recipient": recipient, "message": message},
                      timeout=30)
    try:
        return r.json()
    except Exception:
        return {"status": r.status_code, "body": r.text[:300]}


# ------------------------------------------- Revenue (Stripe official MCP) ----
# Remote: https://mcp.stripe.com — OAuth (browser) or restricted key.
def _stripe_partial_token() -> str | None:
    """TODO(oauth): dashboard OAuth or restricted key stored in ~/.dante/."""
    return os.environ.get("STRIPE_SECRET_KEY") or None


def _stripe_overview() -> dict:
    """Your money, Dante style: balance + last 5 payments + open invoices.
    Uses the Stripe REST API directly with your restricted key — simplest
    server-free path; switch to mcp.stripe.com later for full write tools."""
    key = _stripe_partial_token()
    if not key:
        raise RuntimeError("Stripe not connected — add STRIPE_SECRET_KEY to .env "
                           "(or complete OAuth at mcp.stripe.com)")
    hdr = {"Authorization": f"Bearer {key}"}
    bal = requests.get("https://api.stripe.com/v1/balance", headers=hdr, timeout=20).json()
    payments = requests.get("https://api.stripe.com/v1/charges",
                            headers=hdr, params={"limit": 5}, timeout=20).json()
    return {
        "available": [i["amount"] / 100 for i in bal.get("available", [])],
        "pending": [i["amount"] / 100 for i in bal.get("pending", [])],
        "recent_payments": [
            {"amount": c["amount"] / 100, "currency": c["currency"],
             "paid": c["paid"], "desc": c.get("description")}
            for c in payments.get("data", [])
        ],
    }


# --------------------------------------------- Meetings (beyond calendar) -----
def _meetings_upcoming(date: str | None = None) -> dict:
    """Meetings live in the calendar. Meet/Zoom links extracted from events.
    Zoom-MCP enrichment (search_meetings) joins when mcp.json Zoom is configured."""
    events = _calendar_list(date=date)
    raw = events.get("events", [])
    meetings = []
    for ev in (raw if isinstance(raw, list) else []):
        text = json.dumps(ev)
        if "meet.google.com" in text or "zoom.us" in text:
            meetings.append(ev)
    return {"meetings": meetings, "calendar": raw if not meetings else meetings,
            "note": "links extracted from calendar events"}
