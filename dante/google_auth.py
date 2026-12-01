"""Google OAuth for Dante — Calendar, Gmail, YouTube Analytics.

One-time consent dance:
    python -m dante.google_auth
    -> a Google window opens in your browser
    -> you approve your own agent
    -> refresh token saved to ~/.dante/google_token.json (private, local)

After that, Dante's calendar/gmail/youtube tools work until you revoke.
Re-scopes (adding YouTube later): delete the token file, run again.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from dotenv import load_dotenv

from .state import ROOT

load_dotenv(str(Path(ROOT) / ".env") if (Path(ROOT) / ".env").exists() else None)

SCOPES = [
    "https://www.googleapis.com/auth/calendar.events",   # read + create events
    "https://www.googleapis.com/auth/gmail.readonly",    # search threads
    "https://www.googleapis.com/auth/gmail.compose",      # create drafts
    "https://www.googleapis.com/auth/yt-analytics.readonly",  # channel metrics
    "https://www.googleapis.com/auth/youtube.readonly",   # channel info
]
TOKEN_PATH = Path.home() / ".dante" / "google_token.json"


def _client_config() -> dict:
    cid = os.environ.get("GOOGLE_CLIENT_ID")
    csec = os.environ.get("GOOGLE_CLIENT_SECRET")
    if not cid or not csec:
        raise RuntimeError(
            "GOOGLE_CLIENT_ID / GOOGLE_CLIENT_SECRET missing in ~/dante-agent/.env "
            "(create an OAuth Desktop client at console.cloud.google.com)")
    return {
        "installed": {
            "client_id": cid,
            "client_secret": csec,
            "auth_uri": "https://accounts.google.com/o/oauth2/auth",
            "token_uri": "https://oauth2.googleapis.com/token",
            "auth_provider_x509_cert_url": "https://www.googleapis.com/oauth2/v1/certs",
            "redirect_uris": ["http://localhost"],
        }
    }


def authorized() -> bool:
    return TOKEN_PATH.exists()


def consent_flow() -> str:
    """Opens the browser, stores the refresh token. Returns status string."""
    from google_auth_oauthlib.flow import InstalledAppFlow

    flow = InstalledAppFlow.from_client_config(_client_config(), SCOPES)
    creds = flow.run_local_server(
        port=8080, open_browser=True,
        success_message="Dante is in. You can close this tab.",
    )
    TOKEN_PATH.parent.mkdir(exist_ok=True)
    TOKEN_PATH.write_text(creds.to_json())
    os.chmod(TOKEN_PATH, 0o600)
    return f"authorized — token saved to {TOKEN_PATH} ({len(SCOPES)} scopes)"


def creds():
    """Valid Credentials with silent refresh (used by mcp_tools)."""
    if not TOKEN_PATH.exists():
        raise RuntimeError(
            "no Google token — run: python -m dante.google_auth (one-time browser consent)")
    from google.oauth2.credentials import Credentials

    c = Credentials.from_authorized_user_file(str(TOKEN_PATH), SCOPES)
    if not c.valid:
        from google.auth.transport.requests import Request

        c.refresh(Request())
        TOKEN_PATH.write_text(c.to_json())
    return c


def revoke_local():
    """Forgets the token locally (Google-side stays revocable at myaccount.google.com/permissions)."""
    if TOKEN_PATH.exists():
        TOKEN_PATH.unlink()
        return "local token deleted — revoke the app at myaccount.google.com/permissions"
    return "no token stored"


if __name__ == "__main__":
    if "--revoke" in sys.argv:
        print(revoke_local())
    elif authorized():
        print("already authorized:", TOKEN_PATH)
        print("(delete the file or run --revoke to re-consent with different scopes)")
    else:
        print(consent_flow())
