"""Perplexity Computer MCP client — Dante's cloud-browsing right hand.

Server: https://www.perplexity.ai/rest/computer/mcp
Auth:   OAuth 2.0 (PKCE + dynamic client registration), your Perplexity account.
Token:  ~/.dante/pplx_computer_token.json  (chmod 600, local only)

One-time consent:
    python -m dante.perplexity_computer     # browser opens -> approve -> done

Client protocol: Streamable HTTP (JSON-RPC over POST, may answer SSE).
"""

from __future__ import annotations

import json
import os
import secrets
import hashlib
import base64
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import requests
from dotenv import load_dotenv

from .state import ROOT

load_dotenv(str(Path(ROOT) / ".env") if (Path(ROOT) / ".env").exists() else None)

MCP_URL = "https://www.perplexity.ai/rest/computer/mcp"
TOKEN_PATH = Path.home() / ".dante" / "pplx_computer_token.json"
CALLBACK_PORT = 8769
CLIENT_NAME = "Dante Agent"


# ------------------------------------------------------------- discovery -----
def _metadata() -> dict:
    """RFC 9728-ish discovery: 401 -> protected-resource metadata -> auth-server metadata."""
    r = requests.get(MCP_URL, headers={"Accept": "application/json, text/event-stream"},
                     timeout=30)
    if r.status_code != 401:
        raise RuntimeError(f"expected 401 challenge from {MCP_URL}, got {r.status_code}")
    auth = r.headers.get("WWW-Authenticate", "")
    if "resource_metadata=" in auth:
        rm_url = auth.split('resource_metadata="')[1].split('"')[0]
    else:
        rm_url = urllib.parse.urljoin(MCP_URL, "/.well-known/oauth-protected-resource")
    rm = requests.get(rm_url, timeout=30).json()
    auth_server = rm.get("authorization_servers", [None])[0]
    if not auth_server:
        raise RuntimeError("no authorization_servers in resource metadata")
    as_url = auth_server.rstrip("/")
    for suffix in ("/.well-known/oauth-authorization-server",
                   "/.well-known/openid-configuration"):
        meta = requests.get(as_url + suffix, timeout=30)
        if meta.ok:
            return meta.json()
    raise RuntimeError("no authorization-server metadata found")


def _register(meta: dict) -> dict:
    reg = meta.get("registration_endpoint")
    if not reg:
        raise RuntimeError("no dynamic client registration endpoint — "
                           "Perplexity may require manual client setup")
    r = requests.post(reg, json={
        "client_name": CLIENT_NAME,
        "redirect_uris": [f"http://localhost:{CALLBACK_PORT}/callback"],
        "grant_types": ["authorization_code", "refresh_token"],
        "response_types": ["code"],
        "token_endpoint_auth_method": "none",   # public client + PKCE
    }, timeout=30)
    r.raise_for_status()
    return r.json()


# --------------------------------------------------------------- consent -----
def authorized() -> bool:
    return TOKEN_PATH.exists()


def _pkce() -> tuple[str, str]:
    verifier = base64.urlsafe_b64encode(secrets.token_bytes(48)).decode().rstrip("=")
    challenge = base64.urlsafe_b64encode(
        hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    return verifier, challenge


def _wait_callback() -> dict:
    got = {}

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a): pass
        def do_GET(self):
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            if "code" in q:
                got["code"] = q["code"][0]
                self.send_response(200)
            else:
                got["error"] = q.get("error", ["?"])[0]
                self.send_response(400)
            self.send_header("Content-Type", "text/html")
            body = (b"<h2 style='font-family:sans-serif'>Dante is in."
                    b"<br>You can close this tab.</h2>")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    srv = HTTPServer(("localhost", CALLBACK_PORT), H)
    threading.Thread(target=srv.handle_request, daemon=True).start()
    for _ in range(300):                      # 5 min max
        if got or not srv:
            if got:
                break
        time.sleep(1)
    srv.server_close()
    if "error" in got:
        raise RuntimeError(f"consent failed: {got['error']}")
    if "code" not in got:
        raise RuntimeError("no consent callback within 5 minutes")
    return got


def consent_flow() -> str:
    meta = _metadata()
    client = _register(meta)
    verifier, challenge = _pkce()
    state = secrets.token_urlsafe(16)
    url = meta["authorization_endpoint"] + "?" + urllib.parse.urlencode({
        "response_type": "code",
        "client_id": client["client_id"],
        "redirect_uri": f"http://localhost:{CALLBACK_PORT}/callback",
        "scope": " ".join(meta.get("scopes_supported", ["openid", "profile"])),
        "state": state,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    })
    import webbrowser
    threading.Timer(0.5, webbrowser.open, args=[url]).start()

    cb = _wait_callback()
    r = requests.post(meta["token_endpoint"], data={
        "grant_type": "authorization_code",
        "code": cb["code"],
        "client_id": client["client_id"],
        "redirect_uri": f"http://localhost:{CALLBACK_PORT}/callback",
        "code_verifier": verifier,
    }, timeout=30)
    r.raise_for_status()
    tok = r.json()
    TOKEN_PATH.parent.mkdir(exist_ok=True)
    TOKEN_PATH.write_text(json.dumps({**tok, "client_id": client["client_id"]}))
    os.chmod(TOKEN_PATH, 0o600)
    return f"authorized — token saved to {TOKEN_PATH}"


def _token() -> str:
    if not TOKEN_PATH.exists():
        raise RuntimeError("no Perplexity Computer token — run: "
                           "python -m dante.perplexity_computer (one-time browser consent)")
    tok = json.loads(TOKEN_PATH.read_text())
    # silent refresh if expired
    if tok.get("expires_at") and time.time() > tok["expires_at"] - 60 and tok.get("refresh_token"):
        meta = _metadata()
        client_id = tok.get("client_id")
        r = requests.post(meta["token_endpoint"], data={
            "grant_type": "refresh_token",
            "refresh_token": tok["refresh_token"],
            "client_id": client_id,
        }, timeout=30)
        r.raise_for_status()
        tok.update(r.json(), client_id=client_id)
        if "expires_in" in tok:
            tok["expires_at"] = time.time() + tok["expires_in"]
        TOKEN_PATH.write_text(json.dumps(tok))
    return tok["access_token"]


# --------------------------------------------------- MCP protocol (Streamable HTTP)
def _post(payload: dict, session_id: str | None = None) -> requests.Response:
    headers = {"Authorization": f"Bearer {_token()}",
               "Content-Type": "application/json",
               "Accept": "application/json, text/event-stream"}
    if session_id:
        headers["Mcp-Session-Id"] = session_id
    return requests.post(MCP_URL, json=payload, headers=headers, timeout=180)


def _parse_body(r: requests.Response) -> dict:
    """Answer may be plain JSON or an SSE stream — handle both."""
    if "text/event-stream" in r.headers.get("Content-Type", ""):
        for line in r.text.splitlines():
            if line.startswith("data:"):
                try:
                    return json.loads(line[5:].strip())
                except Exception:
                    continue
        return {}
    try:
        return r.json()
    except Exception:
        return {}


def _rpc(method: str, params: dict | None = None, session_id: str | None = None,
         notify: bool = False, _id: int | None = None) -> tuple[dict, str | None]:
    payload = {"jsonrpc": "2.0", "method": method}
    if params is not None:
        payload["params"] = params
    if not notify:
        payload["id"] = _id if _id is not None else 1
    r = _post(payload, session_id)
    if not r.ok:
        raise RuntimeError(f"{method} -> HTTP {r.status_code}: {r.text[:300]}")
    body = _parse_body(r)
    return body, r.headers.get("Mcp-Session-Id") or session_id


def _session() -> str | None:
    _, sid = _rpc("initialize", {
        "protocolVersion": "2025-03-26",
        "capabilities": {},
        "clientInfo": {"name": CLIENT_NAME, "version": "1.0"},
    })
    _rpc("notifications/initialized", session_id=sid, notify=True)
    return sid


def tools_list() -> list:
    sid = _session()
    body, _ = _rpc("tools/list", session_id=sid)
    return body.get("result", {}).get("tools", [])


def call_tool(name: str, arguments: dict, timeout_poll: int = 240) -> dict:
    sid = _session()
    body, _ = _rpc("tools/call", {"name": name, "arguments": arguments},
                   session_id=sid)
    res = body.get("result", {})
    if res.get("isError"):
        return {"error": json.dumps(res.get("content", []))[:500]}
    out = []
    for c in res.get("content", []):
        if c.get("type") == "text":
            out.append(c.get("text", ""))
        else:
            out.append(json.dumps(c)[:400])
    return {"tool": name, "output": "\n".join(out)[:4000] or "(no output)"}


def revoke_local():
    if TOKEN_PATH.exists():
        TOKEN_PATH.unlink()
        return "local Perplexity Computer token deleted"
    return "no token stored"


if __name__ == "__main__":
    import sys
    if "--revoke" in sys.argv:
        print(revoke_local())
    elif "--tools" in sys.argv:
        print(json.dumps([t.get("name") for t in tools_list()], indent=1))
    elif authorized():
        print("already authorized:", TOKEN_PATH)
        print("tools:", json.dumps([t.get("name") for t in tools_list()], indent=1))
    else:
        print(consent_flow())
        print("tools:", json.dumps([t.get("name") for t in tools_list()], indent=1))
