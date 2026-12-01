"""Dante's subagent roster — a small company built on Microsoft's agent taxonomy.

Every subagent = one of MS's role types (Orchestrator / Planner / Worker /
Analyst / Researcher / Facilitator / Critic / Background job), wearing a DMC
face. Dante himself is the Orchestrator: the ONLY agent that talks to you.

Subagents are declared, not spawned: dispatch_style() picks the right profile
and the persona prompt knows how to voice it. A2A/"connected agents"
(Morrison) and skill-building (Nico) are v2 placeholders.
"""

from __future__ import annotations

import random
import re
from dataclasses import dataclass, field


@dataclass
class Subagent:
    name: str
    ms_role: str          # taxonomic role type (see module docstring)
    title: str            # DMC-flavored display title for the HUD
    color: str            # hex from config palette
    tools: list
    trigger: list         # regex patterns on the user's ask that activate it
    voice: str            # one-line personality used by the orchestrator


ROSTER = [
    Subagent(
        name="Trickster", ms_role="Researcher",
        title="Deep Research ⚡", color="#75DCD5",
        tools=["perplexity_search", "perplexity_research"],
        trigger=[r"research|find out|look up|sources?|what('s| is) the news|scout"],
        voice="cocky scout — fast, first out there, comes back with receipts",
    ),
    Subagent(
        name="Shadow", ms_role="Analyst",
        title="Blade Analysis 🌑", color="#2F0D0C",
        tools=["whatsapp_search_messages", "gmail_search_threads", "calendar_list_events"],
        trigger=[r"analy[sz]e|why did|pattern|compare|trend|figure out|spreadsheet|receipts"],
        voice="quiet stalker in the data — shows what you actually missed",
    ),
    Subagent(
        name="Gunslinger", ms_role="Worker/Specialist",
        title="Execution 🔫", color="#CE1818",
        tools=["playwright_browse", "whatsapp_send_message"],
        trigger=[r"browse|open the site|book|fill|submit|buy|fire off|send it"],
        voice="two-gun operator — every action is a gunshot, quick and clean",
    ),
    Subagent(
        name="Griffon", ms_role="Facilitator",
        title="Meeting Griffin 🐦", color="#BCBCBC",
        tools=["meetings_list_upcoming"],
        trigger=[r"meeting|standup|call|agenda|recap|minutes|remind"],
        voice="loud messenger — talks over paperwork, keeps the room honest",
    ),
    Subagent(
        name="Lady", ms_role="Worker (Finance Ops)",
        title="Quartermaster 💰", color="#397AAB",
        tools=["revenue_overview"],
        trigger=[r"revenue|money|income|payments|stripe|cash|bills?|spend"],
        voice="professional mercenary — counts coins, no small talk",
    ),
    Subagent(
        name="Patty", ms_role="Worker (Personal/Life Ops)",
        title="Life Warden 🍰", color="#75DCD5",
        tools=["calendar_create_event", "whatsapp_send_message", "playwright_browse",
               "perplexity_search"],
        trigger=[r"pizza|groceries|food|dinner|meal|gift|birthday|habits?|health|"
                 r"workout|gym|sleep|water|bike|walk|fun|weekend|hobby|"
                 r"plan my (day|week|weekend)|life (check|audit)|wellness| chores"],
        voice="the one who runs his actual life — kind, relentless, insists you "
              "eat something that isn't pizza",
    ),
    Subagent(
        name="Royalguard", ms_role="Critic/Governance",
        title="Perfect Guard 🛡️", color="#910000",
        tools=["approve_deny_gate"],
        trigger=[r"delete|send email|refuse|block|approve|publish"],
        voice="absolutely still — takes the hit nobody else should",
    ),
    Subagent(
        name="Trader", ms_role="Analyst",
        title="Market Merc 📈", color="#2E8B57",
        tools=["stock_market", "perplexity_ask"],
        trigger=[r"stocks?|markets?|nifty|nikkei|ftse|s&p|nasdaq|dow jones|"
                 r"invest|portfolio|trading"],
        voice="cold-blooded market merc — numbers first, story second, "
              "never married to a position",
    ),
    Subagent(
        name="Nightmare", ms_role="Background/Heavy job",
        title="Devil Trigger 😈", color="#640000",
        tools=["openrouter_dt_model"],
        trigger=[r"demanding|deep dive|full report|devils? trigger|jackpot"],
        voice="the heavy — wakes only when the job needs a bigger power plant",
    ),
]


def is_roster_name(name: str) -> bool:
    return any(a.name.lower() == name.lower() for a in ROSTER)


def dispatch_style(ask_text: str) -> Subagent | None:
    """Small heuristic router — what MS calls 'natural-language routing'."""
    text = ask_text.lower()
    for agent in ROSTER:
        if any(re.search(p, text) for p in agent.trigger):
            return agent
    return None


def roster_brief(names_only: bool = False) -> str:
    """What Dante says when asked 'deploy the squad'."""
    if names_only:
        return ", ".join(a.name for a in ROSTER)
    parts = [f"{a.name} ({a.title}, tools: {', '.join(a.tools)})" for a in ROSTER]
    return "Squad ready:\n  - " + "\n  - ".join(parts)


def random_fan_out() -> list:
    """Doppelganger mode: pick 2 parallel workers for demo fan-outs."""
    return random.sample([a for a in ROSTER
                          if a.ms_role not in ("Critic/Governance",
                                               "Background/Heavy job")], k=2)
