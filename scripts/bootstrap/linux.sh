#!/usr/bin/env bash
# Set up a Debian/Ubuntu box for the assistant: system packages (apt), uv, Python deps, first config files.
# Run from the repo root:   scripts/bootstrap/linux.sh [--with-node] [--with-tailscale] [--no-voice]
# Safe to run again. Other distros: install the same packages with your package manager (docs/platforms.md).
set -euo pipefail
cd "$(dirname "$0")/../.."

WITH_NODE=0; WITH_TAILSCALE=0; VOICE=1
for arg in "$@"; do
  case "$arg" in
    --with-node) WITH_NODE=1 ;;
    --with-tailscale) WITH_TAILSCALE=1 ;;
    --no-voice) VOICE=0 ;;
    -h|--help) sed -n '2,5p' "$0"; exit 0 ;;
    *) echo "unknown option: $arg" >&2; exit 2 ;;
  esac
done

SUDO=""; [ "$(id -u)" -eq 0 ] || SUDO="sudo"
if ! command -v apt-get >/dev/null 2>&1; then
  echo "This script needs apt (Debian/Ubuntu). Install manually: git ffmpeg curl ca-certificates, then uv." >&2
  exit 1
fi

# git: updates, debugger worktrees · ffmpeg: Opus spoken replies · fonts: usage charts
PKGS=(ca-certificates curl git ffmpeg fonts-dejavu-core)
[ "$WITH_NODE" -eq 1 ] && PKGS+=(nodejs npm)     # only for sub-agents with npx/node MCP servers
$SUDO apt-get update
$SUDO apt-get install -y --no-install-recommends "${PKGS[@]}"

if ! command -v uv >/dev/null 2>&1; then
  curl -LsSf https://astral.sh/uv/install.sh | sh
  export PATH="$HOME/.local/bin:$PATH"
fi

if [ "$WITH_TAILSCALE" -eq 1 ] && ! command -v tailscale >/dev/null 2>&1; then
  curl -fsSL https://tailscale.com/install.sh | sh
  echo "Next: sudo tailscale up && sudo tailscale set --operator=$USER   (lets the service run 'tailscale serve')"
fi

EXTRAS=(--extra secrets)                 # mail password from the Secret Service keyring
[ "$VOICE" -eq 1 ] && EXTRAS+=(--extra voice)   # faster-whisper speech-to-text
uv sync "${EXTRAS[@]}"                   # uv downloads Python 3.12 itself when the distro's is older

for pair in "config.example.yaml:config.yaml" ".env.example:.env" "agents.example.yaml:agents.yaml"; do
  src="${pair%%:*}"; dst="${pair##*:}"
  [ -e "$dst" ] || { cp "$src" "$dst"; echo "created $dst"; }
done
[ -e workspace ] || { cp -r workspace.example workspace; echo "created workspace/"; }
chmod 600 .env

cat <<'NEXT'

Done. Next steps:
  1. Fill in .env and config.yaml (docs/setup.md).
  2. Claude login for this user:   uv run jarvis-claude auth login     (or set ANTHROPIC_API_KEY in .env)
  3. Try it:                       uv run assistant -v
  4. Run it as a service:          python3 scripts/install_service.py      (systemd user unit)
                                   loginctl enable-linger "$USER"          (keep it running after logout)
     Several instances:            uv run jarvis-instances new <name>      (docs/instances.md)
NEXT
