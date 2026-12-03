"""Dante's brain: multi-provider router with cross-provider failover.

Providers (checked in priority order — first key found wins):
  1. nvidia       NVIDIA NIM (NVIDIA_API_KEY), https://integrate.api.nvidia.com/v1
  2. gemini       Google AI Studio (GEMINI_API_KEY)
  3. openrouter   OpenRouter (OPENROUTER_API_KEY)
Override order for one run:  DANTE_BRAIN_PROVIDER=gemini python -m dante.server

Routing per turn:
  - no tools           -> FAST model   (banter, quips)
  - tools requested    -> TOOL model   (agentic turns, function calling)
  - devil_trigger=True -> DT model     (frontier — heavy reasoning)
Failover: provider-internal fallback model first, then cross-provider
(NVIDIA dies -> Gemini answers -> OpenRouter answers).
Models live in config.json -> "brain" (keys prefixed by provider).
"""

from __future__ import annotations

import os
import sys
from dotenv import load_dotenv
from openai import OpenAI

from .state import AgentState, load_config, load_persona, now_line

load_dotenv()

PROVIDERS = {
    "nvidia": {"env": "NVIDIA_API_KEY",
               "base_url": "https://integrate.api.nvidia.com/v1"},
    # last-resort route: second NVIDIA key — deliberately NOT in PRIORITY,
    # only appended to the failover chain when everything else dies
    "nvidia_backup": {"env": "NVIDIA_BACKUP_API_KEY",
                      "base_url": "https://integrate.api.nvidia.com/v1"},
    "gemini": {"env": "GEMINI_API_KEY",
               "base_url": "https://generativelanguage.googleapis.com/v1beta/openai/"},
    "openrouter": {"env": "OPENROUTER_API_KEY",
                   "base_url": "https://openrouter.ai/api/v1",
                   "headers": {"HTTP-Referer": "https://dante.local",
                               "X-Title": "Dante Agent"}},
}
PRIORITY = ["nvidia", "gemini", "openrouter"]


class MissingKeyError(RuntimeError):
    def __init__(self, msg=None):
        super().__init__(msg or
            "No brain key found — set NVIDIA_API_KEY, GEMINI_API_KEY "
            "or OPENROUTER_API_KEY in .env")


_clients = {}  # provider -> cached OpenAI-compatible client


def providers_with_keys() -> list[str]:
    forced = os.environ.get("DANTE_BRAIN_PROVIDER")
    if forced:
        return [forced] + [p for p in PRIORITY if p != forced]
    return [p for p in PRIORITY
            if os.environ.get(PROVIDERS[p]["env"])]


def active_provider() -> str | None:
    ks = providers_with_keys()
    return ks[0] if ks else None


def next_provider(after: str | None) -> str | None:
    ks = providers_with_keys()
    if after in ks and ks.index(after) + 1 < len(ks):
        return ks[ks.index(after) + 1]
    return ks[0] if ks else None


def _get_client(provider: str | None = None) -> tuple[OpenAI, str]:
    p = provider or active_provider()
    if p is None:
        raise MissingKeyError()
    if p not in _clients:
        spec = PROVIDERS.get(p)
        if spec is None:
            raise MissingKeyError()
        _clients[p] = OpenAI(
            api_key=os.environ.get(spec["env"]),
            base_url=spec["base_url"],
            timeout=75.0,          # hang-proof: failover beats a 5-min stall
            default_headers=spec.get("headers") or {})
    return _clients[p], p


def _extra_body(model: str) -> dict:
    # Nemotron thinking models hide their chain-of-thought from the answer
    if "nemotron-3-ultra" in model or "nemotron-3.5-bolt" in model:
        return {"chat_template_kwargs": {"enable_thinking": False}}
    return {}


def _route(cfg: dict, state: AgentState, has_tools: bool,
           provider: str | None = None):
    """Decide model for this turn on the given (or active) provider."""
    p = provider or active_provider()
    brain = cfg["brain"]
    kind = "dt" if state.devil_trigger else ("tool" if has_tools else "fast")
    return brain.get(f"{p}_{kind}_model") or brain.get(f"openrouter_{kind}_model") or p


def ask(state: AgentState, message: str, tools=None, stream: bool = True):
    """One conversational turn. Yields text deltas when streaming."""
    cfg = state.config
    client, provider = _get_client()
    model = _route(cfg, state, tools is not None)

    def _m_for(p, tools_wanted):
        return _route(cfg, state, tools_wanted, provider=p)

    messages = [
        {"role": "system", "content": load_persona(state.vergil) + "\n\n" + now_line()},
        *state.history,
        {"role": "user", "content": message},
    ]

    def _call(p, mdl, msgs=messages, tl=tools):
        return _get_client(p)[0].chat.completions.create(
            model=mdl, messages=msgs, tools=tl or None,
            stream=stream, temperature=cfg["brain"]["temperature"],
            extra_body=_extra_body(mdl) or None)

    resp = None
    tried = []
    chain = [provider] + [q for q in providers_with_keys() if q != provider]
    if os.environ.get(PROVIDERS["nvidia_backup"]["env"]) and "nvidia_backup" not in chain:
        chain.append("nvidia_backup")   # backup key+model tried dead last
    for p in chain:
        attempts = [model if p == provider else _m_for(p, tools is not None)]
        inner_fb = cfg["brain"].get(f"{p}_fallback")
        if inner_fb and inner_fb not in attempts:
            attempts.append(inner_fb)
        for mdl in attempts:
            try:
                resp = _call(p, mdl)
                model = mdl
                provider = p
                break
            except Exception as e:  # down / 503 / no key for p
                print(f"[brain] {p}:{mdl} failed ({e.__class__.__name__})",
                      file=sys.stderr)
                tried.append(f"{p}:{mdl}")
                if not isinstance(e, (KeyError, MissingKeyError)):
                    _clients.pop(p, None)
        if resp is not None:
            break
    if resp is None:
        raise MissingKeyError(
            "all brain routes failed — tried: " + ", ".join(tried or ["—"]))

    if not stream:
        yield resp.choices[0].message
        return

    buf, first = "", True
    for chunk in resp:
        if not getattr(chunk, "choices", None):
            continue
        delta = chunk.choices[0].delta
        text = getattr(delta, "content", None) or ""
        if not text:
            continue
        if first:
            buf += text
            # release the first sentence as soon as it's complete so TTS can start
            if any(pn in text for pn in ".!?…"):
                yield buf
                buf, first = "", False
            continue
        buf += text
        if any(pn in buf for pn in ".!?…\n"):
            yield buf
            buf = ""
    if buf:
        yield buf
