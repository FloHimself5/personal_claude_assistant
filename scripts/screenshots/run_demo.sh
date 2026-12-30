#!/usr/bin/env bash
# Start the fictional demo instance (port 8799, JARVIS_DEMO=1) in the foreground and print a pairing code.
# The Android emulator reaches it at http://10.0.2.2:8799. Ctrl-C stops it.
#   scripts/screenshots/run_demo.sh [--no-seed]
# Nothing here touches your real instances: own root (JARVIS_DEMO_ROOT, default ~/Jarvis-demo), no tokens.
set -euo pipefail
cd "$(dirname "$0")/../.."

export JARVIS_ROOT="${JARVIS_DEMO_ROOT:-$HOME/Jarvis-demo}"
export JARVIS_HOME="$JARVIS_ROOT/instances/demo"
export JARVIS_DEMO=1
PORT="${JARVIS_DEMO_PORT:-8799}"

# no real credentials from the calling shell
unset DISCORD_TOKEN ANTHROPIC_API_KEY BRAVE_API_KEY DASHBOARD_TOKEN ZEPP_EMAIL ZEPP_PASSWORD \
  GITHUB_TOKEN OPENAI_API_KEY HTTP_PROXY HTTPS_PROXY ALL_PROXY http_proxy https_proxy all_proxy || true

if [ "${1:-}" != "--no-seed" ]; then
  uv run python scripts/screenshots/seed_demo.py --root "$JARVIS_ROOT"
else
  uv run python - <<PY
import sys; sys.path.insert(0, "scripts/screenshots")
import seed_demo; from pathlib import Path
seed_demo.check_env_file(Path("$JARVIS_HOME/.env"))
PY
fi

uv run python scripts/screenshots/demo_server.py &
SERVER=$!
trap 'kill "$SERVER" 2>/dev/null || true; wait "$SERVER" 2>/dev/null || true' EXIT INT TERM

for _ in $(seq 1 60); do
  curl -fsS "http://127.0.0.1:$PORT/healthz" >/dev/null 2>&1 && break
  kill -0 "$SERVER" 2>/dev/null || { echo "demo server exited" >&2; exit 1; }
  sleep 1
done

echo
echo "Demo is up on http://127.0.0.1:$PORT (emulator: http://10.0.2.2:$PORT). Pair the emulator app:"
uv run app-pair
wait "$SERVER"
