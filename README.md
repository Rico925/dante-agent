# 🗡️ Dante Agent

**A Devil May Cry–themed personal AI agent that lives on your Mac.** It recognizes your face and voice, answers in Dante's own voice, controls your browser and apps through22 tools, and keeps one connected, encrypted memory of everything — with a mission-control HUD you can run in a browser or as a desktop app.

![Dante HUD](docs/hud.png)

## What it does

- **Face + voice recognition** (on-device) → notices when you sit down, greets you by name
- **Devil Trigger arrival** → sigil ignition, voice quip, then a board briefing with calendar, unread mail and **today's top news stories**
- **Style-routed subagents** → Trickster (research), Gunslinger (browser), Royalguard (approvals), Griffon, Lady, Patty and more — each a different model routing style
- **22 MCP tools** → Google Calendar, Gmail, WhatsApp, Stripe revenue, Playwright browser control, Mac control, sports scores, stocks, shop search, and keyless news from top sources (BBC, NPR, Al Jazeera, DW, France 24, The Verge, Hacker News)
- **Dante's voice** → Fish Audio TTS with Dante/Vergil reference voices, streaming sentence by sentence
- **Real brains, routed per turn** → NVIDIA NIM (default), OpenRouter, or Gemini; fast banter / tool calls / Devil Trigger frontier model — with Perplexity → Gemini grounding → DuckDuckGo fallbacks so live web answers never die with one provider
- **One connected memory** → a single encrypted SQLite store instead of scattered JSON files (details below)

## How it works

```
 HUD (browser)  ·  hud-app (Electron desktop app)  ·  python -m dante.main (voice+camera)
        │  POST /ask
 dante/server.py ──── persona prompt + conversation window +22 tool schemas
        │
 dante/brain.py ────── routes the turn: fast / tools / Devil Trigger
        │                 (NVIDIA · OpenRouter · Gemini)
 dante/mcp_tools.py ── tool dispatch → MCP servers, REST fallbacks, keyless feeds
        │
 dante/state.py ────── one shared AgentState
        └─ memory_store.py ─ SQLCipher (encrypted) + WAL + FTS5 retrieval
```

**Design rule everywhere:** best-effort, never crash. A missing key, a dead MCP or a corrupt memory file degrades one layer and says so honestly instead of taking the process down.

## Quick start

```bash
git clone <this-repo> && cd dante-agent
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env        # then fill in the keys (table below)

#1. Voice:
python -m dante.tts "Let's rock, baby."

#2. Brain:
python -m dante.brain "who are you?"

#3. HUD (browser):
./serve_hud.sh              # -> http://localhost:8765/hud/

#4. HUD (desktop app — own window, no browser chrome):
cd hud-app && npm install && npm start

#5. Full app (face + voice + Devil Trigger):
python -m dante.main --no-camera   # or with the camera once enrolled
```

### Keys

| Env var | Where to get it | Without it |
|---|---|---|
| `NVIDIA_API_KEY` | NVIDIA NIM (default brain) | falls through to other providers |
| `OPENROUTER_API_KEY` | openrouter.ai → Keys | banter/tool/DT backups unavailable |
| `GEMINI_API_KEY` | Google AI Studio | grounding fallback unavailable |
| `FISH_API_KEY` | fish.audio → API | silent mode, no Dante voice |
| `PERPLEXITY_API_KEY` | perplexity.ai API portal | falls back to Gemini/DDG search |
| `GOOGLE_OAUTH_*` | Google Cloud console → OAuth client | calendar/gmail tools offline |
| `STRIPE_SECRET_KEY` | Stripe, **restricted read-only key** | revenue panel offline |

Everything else works keyless: news feeds, stocks, sports, browser control.

`config.json` holds voice reference IDs, model routing and the HUD palette.
`mcp.json` + `./setup_mcps.sh` wire up the MCP servers (Playwright needs `node`).

## Memory: one connected, encrypted store

`memory/memory.db` — a single SQLCipher database (WAL mode) replaces the usual
pile of `history.json` / `rag_store.jsonl` / `long_term.md` files:

| Table | What it holds |
|---|---|
| `messages` | every turn — the brain's recent window **and** permanent RAG history, same rows |
| `rules` | standing rules you state ("cricket before stocks in the morning") |
| `day_summaries` | one rollup per finished day, **linked to researched real-world events** for that date |

- **Encrypted at rest** — key generated locally in `memory/memory.key` (never committed, never derived from your API keys)
- **FTS5 + BM25 retrieval** — relevance-ranked recall for old conversations (rag-blueprint's hybrid search at one-table scale)
- **Concurrency-safe** — WAL + transactional claims; tested with parallel writers
- Falls back to plain sqlite3 if `sqlcipher3` is missing; an unreadable DB never blocks boot (it starts empty and says so)

## Tests

| Run | Checks |
|---|---|
| `python tests_memory.py` | encryption, rules dedupe, day-summary claims, legacy migration, concurrent writes, lost-key fallback |
| `python tests_rag_eval.py` | **recall@4 = 94%** floor0.85 on a synthetic dataset (`evals/`) |
| `python tests_news.py` | RSS parsing (RSS2 + RDF), live top-source fetch, source guard, topic search |
| `python tests_smoke.py` | imports,22 tool schemas, missing-key behavior, DT arrival loop |
| `python tests_activity.py` | HUD activity bridge + live F1 lane |

## Project layout

```
dante-agent/
├── README.md
├── requirements.txt
├── .env.example            # copy to .env and fill keys (never commit .env)
├── mcp.json                # MCP server config
├── config.json             # voice, models, palette
├── setup_mcps.sh           # one-shot local MCP setup
├── serve_hud.sh            # HUD + API on :8765
├── personas/               # system prompts (Dante, Vergil)
├── hud/                    # HUD web UI (served by dante.server)
├── hud-app/                # Electron shell -> HUD as a desktop app
├── docs/hud.png
├── evals/rag_eval_dataset.py
├── tests_{smoke,memory,rag_eval,news,activity}.py
└── dante/
    ├── main.py             # orchestrator (face + voice loop)
    ├── server.py           # HUD API + the /ask processor
    ├── brain.py            # provider routing + fallbacks
    ├── mcp_tools.py        #22 tools: news, sports, stocks, calendar, …
    ├── memory_store.py     # encrypted SQLite memory (WAL + FTS5)
    ├── state.py            # shared AgentState
    ├── persona.py          # system prompt loader
    ├── tts.py / stt.py     # Fish Audio voice / faster-whisper
    ├── perception.py       # face + voice fusion
    ├── devil_trigger.py    # arrival state machine + daily briefing
    └── obsidian.py         # optional vault mirror
```

## Optional: agent skills

The retrieval eval and its synthetic dataset were built with NVIDIA's agent skills:

```bash
npx skills add NVIDIA/skills --skill rag-blueprint
npx skills add NVIDIA/skills --skill data-designer
```

They live in `.agents/skills/` (gitignored — reinstall instead of cloning them).

## Status / roadmap

- ✅ HUD + desktop app, encrypted memory, RAG eval, top-source news
- ⚠️ Google MCPs need the OAuth dance (Developer Preview flags are in-file)
- 📷 Perception needs enrollment first (`python dante/enroll.py`)
- 🎵 Drop `assets/dt_sting.mp3` (any DMC-style riff you own) for the arrival sting

## License

[MIT](LICENSE) — Devil May Cry is Capcom's; this is a fan-made personal agent.
