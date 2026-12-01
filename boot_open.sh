#!/bin/zsh
# Dante boot opener — waits for the server (which the other LaunchAgent
# starts at login), then opens the HUD. Runs silently in the background.
URL="http://localhost:8765/hud/"
MAX=60                                    # max seconds to wait for first boot
i=0
until curl -sf --max-time 2 http://localhost:8765/state >/dev/null 2>&1; do
  sleep 1; i=$((i+1))
  [ $i -ge $MAX ] && exit 0               # server never came up; give up quietly
done
sleep 2                                   # let it settle, then show the shop
open "$URL"
exit 0
