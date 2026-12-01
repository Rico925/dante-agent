#!/bin/zsh
# One-shot local MCP setup for Dante on macOS.
# Installs whatever Dante can run fully locally; credential steps are printed.
set -e

BREW_MISSING=()
command -v node >/dev/null || BREW_MISSING+=("node")
command -v uv >/dev/null || BREW_MISSING+=(uv)
command -v ffmpeg >/dev/null || BREW_MISSING+=("ffmpeg")  # WhatsApp audio messages

if [ ${#BREW_MISSING[@]} -gt 0 ]; then
  echo "==> Installing missing tools via Homebrew: ${BREW_MISSING[*]}"
  brew install "${BREW_MISSING[@]}"
fi

echo "==> 1/4 Playwright MCP (browser hands)"
npx -y @playwright/mcp@latest --version || true        # warm the npx cache
python3 -m playwright install chromium 2>/dev/null || true

echo "==> 2/4 WhatsApp MCP (local bridge — messages never leave this Mac)"
if [ ! -d "$HOME/whatsapp-mcp" ]; then
  git clone https://github.com/lharries/whatsapp-mcp.git "$HOME/whatsapp-mcp"
fi
cd "$HOME/whatsapp-mcp/whatsapp-bridge" && go build -o whatsapp-bridge 2>/dev/null \
  || echo "     (Go needed — 'brew install go', then rerun this line)"
echo "     LATER, to pair: run the bridge, scan the QR from your phone."
echo "     All message history is stored ONLY in local SQLite."

echo "==> 3/4 Zoom (optional): create a General App at marketplace.zoom.us"
echo "     then put credentials in .env — see mcp.json zoom note."

echo "==> 4/4 Secrets to add in .env when ready:"
echo "     STRIPE_SECRET_KEY=sk_test_...   (revenue: restricted key, READ-only)"
echo "     PERPLEXITY_API_KEY=pplx-..."
echo "     OPENROUTER_API_KEY=... / FISH_API_KEY=...  (brain + Dante voice)"

echo
echo "Done. Dante's arsenal is on the machine — creds activate the guns."
