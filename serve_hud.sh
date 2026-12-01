#!/bin/zsh
# Dante HUD + API on http://localhost:8765 — served by dante.server, NOT a
# static file server. (A static http.server cannot answer /state, /ask,
# /task_status or /speak, so the HUD would fall back to DEMO silently.)
cd "$(dirname "$0")" >/dev/null
URL="http://localhost:8765/hud/"

# already running (LaunchAgent usually starts it at login) — just open it.
# -f matters: a stray static server answers localhost too, but 404s /state.
if curl -sf --max-time 2 http://localhost:8765/state 2>/dev/null | grep -q '"mode"'; then
  echo "Dante already running: $URL"
  open "$URL"
  exit 0
fi

# port held by something that is not Dante — say so instead of failing weirdly
if lsof -nP -iTCP:8765 -sTCP:LISTEN >/dev/null 2>&1; then
  echo "Port 8765 is taken by another process; Dante's API would be unreachable."
  lsof -nP -iTCP:8765 -sTCP:LISTEN | tail -n +2
  exit 1
fi

PY=.venv/bin/python
[ -x "$PY" ] || PY=python3
echo "Dante HUD: $URL  (Ctrl-C to stop)"
exec "$PY" -m dante.server
