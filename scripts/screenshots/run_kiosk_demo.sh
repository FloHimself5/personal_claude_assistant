#!/usr/bin/env bash
# Try the Steam Deck kiosk page on a laptop: the fictional demo instance (port 8799, see run_demo.sh) plus a Chrome
# app window of 1280x800 (the Deck's screen) in its own throwaway profile. Ctrl-C stops both.
#   scripts/screenshots/run_kiosk_demo.sh [--no-seed] [--headless-shot out.png]
# Nothing here touches your real instances: own root (JARVIS_DEMO_ROOT, default ~/Jarvis-demo), no tokens, and the
# Chrome profile lives in that root too. The microphone prompt is auto-allowed for this profile only.
# Not available on a laptop: the screen brightness buttons (KDE on Linux) and the real touch feel; use Chrome's
# DevTools device toolbar (Ctrl+Shift+M) to emulate touch.
set -euo pipefail
cd "$(dirname "$0")/../.."

export JARVIS_ROOT="${JARVIS_DEMO_ROOT:-$HOME/Jarvis-demo}"
export JARVIS_HOME="$JARVIS_ROOT/instances/demo"
export JARVIS_DEMO=1
PORT="${JARVIS_DEMO_PORT:-8799}"
URL="http://localhost:$PORT/kiosk"
PROFILE="$JARVIS_ROOT/chrome-kiosk-profile"
SHOT=""
SEED=1
while [ $# -gt 0 ]; do
  case "$1" in
    --no-seed) SEED=0 ;;
    --headless-shot) SHOT="${2:?--headless-shot needs a file name}"; shift ;;
    *) echo "unknown option $1" >&2; exit 2 ;;
  esac
  shift
done

# no real credentials from the calling shell
unset DISCORD_TOKEN ANTHROPIC_API_KEY BRAVE_API_KEY DASHBOARD_TOKEN ZEPP_EMAIL ZEPP_PASSWORD \
  GITHUB_TOKEN OPENAI_API_KEY HTTP_PROXY HTTPS_PROXY ALL_PROXY http_proxy https_proxy all_proxy || true

if [ "$SEED" = 1 ]; then
  uv run python scripts/screenshots/seed_demo.py --root "$JARVIS_ROOT"
fi
uv run python scripts/screenshots/kiosk_demo_config.py "$JARVIS_HOME/config.yaml"

CHROME="${CHROME:-/Applications/Google Chrome.app/Contents/MacOS/Google Chrome}"
[ -x "$CHROME" ] || { echo "Chrome not found at $CHROME (set CHROME=...)" >&2; exit 1; }

uv run python scripts/screenshots/demo_server.py &
SERVER=$!
cleanup() {
  kill "$SERVER" 2>/dev/null || true
  pkill -f -- "--user-data-dir=$PROFILE" 2>/dev/null || true
  wait "$SERVER" 2>/dev/null || true
}
trap cleanup EXIT INT TERM

for _ in $(seq 1 90); do
  curl -fsS "http://127.0.0.1:$PORT/healthz" >/dev/null 2>&1 && break
  kill -0 "$SERVER" 2>/dev/null || { echo "demo server exited" >&2; exit 1; }
  sleep 1
done

mkdir -p "$PROFILE"
if [ -n "$SHOT" ]; then
  "$CHROME" --headless=new --disable-gpu --user-data-dir="$PROFILE" --window-size=1280,800 \
    --virtual-time-budget=12000 --use-fake-ui-for-media-stream --screenshot="$SHOT" "$URL" >/dev/null 2>&1
  echo "screenshot: $SHOT"
  exit 0
fi

echo "Demo kiosk: $URL (window 1280x800). Ctrl-C here stops the demo."
"$CHROME" --user-data-dir="$PROFILE" --app="$URL" --window-size=1280,800 --window-position=40,40 \
  --no-first-run --no-default-browser-check --use-fake-ui-for-media-stream >/dev/null 2>&1 &
wait "$SERVER"
