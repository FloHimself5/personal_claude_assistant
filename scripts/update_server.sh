#!/usr/bin/env bash
# Update a Jarvis server from another machine: runs `jarvis-instances update` there over ssh (docs/updating.md).
# Usage: scripts/update_server.sh [--host <ssh-host>] [--dir <checkout on the server>] [update options]
#   scripts/update_server.sh --host myserver --dir '~/jarvis' --dry-run     # changes nothing
#   scripts/update_server.sh --host myserver --dir '~/jarvis'               # newest version tag
#   ... --to v1.2.3 | --to main | --status | --rollback | --force
# Host and folder also come from JARVIS_UPDATE_HOST and JARVIS_UPDATE_DIR (default ~/jarvis).
# The update runs detached on the server: when the connection drops it goes on, --status shows the result.
set -uo pipefail

HOST="${JARVIS_UPDATE_HOST:-}"; DIR="${JARVIS_UPDATE_DIR:-~/jarvis}"; ARGS=()
while [ $# -gt 0 ]; do
  case "$1" in
    --host) [ $# -gt 1 ] || { echo "--host needs a value" >&2; exit 2; }; HOST="$2"; shift ;;
    --dir) [ $# -gt 1 ] || { echo "--dir needs a value" >&2; exit 2; }; DIR="$2"; shift ;;
    -h|--help) sed -n '2,8p' "$0"; exit 0 ;;
    *) ARGS+=("$1") ;;
  esac
  shift
done
[ -n "$HOST" ] || { echo "which server? --host <ssh-host> or JARVIS_UPDATE_HOST" >&2; exit 2; }
case "$HOST" in -*) echo "not a host name: $HOST" >&2; exit 2 ;; esac

QUOTED="$(printf '%q ' "$DIR" ${ARGS[@]+"${ARGS[@]}"})"
# Read by bash on the server. A server from before this command existed gets the updater's code from
# origin/main into a cache folder; its checkout is not touched by that.
ssh -o ServerAliveInterval=15 -o ServerAliveCountMax=4 "$HOST" "bash -s -- $QUOTED" <<'REMOTE'
set -u
dir="$1"; shift
case "$dir" in "~") dir="$HOME" ;; "~/"*) dir="$HOME/${dir#"~/"}" ;; esac
cd "$dir" 2>/dev/null || { echo "no folder $dir on the server (--dir)" >&2; exit 2; }
[ -x .venv/bin/python ] || { echo "no .venv in $dir: is this the checkout?" >&2; exit 2; }
if [ ! -f src/personal_claude_assistant/instances/update/cli.py ]; then
  cache="${XDG_CACHE_HOME:-$HOME/.cache}/jarvis-updater"
  git fetch --quiet --tags origin || { echo "git fetch failed" >&2; exit 1; }
  rm -rf "$cache" && mkdir -p "$cache" || exit 1
  git archive origin/main src/personal_claude_assistant | tar -x -C "$cache" || exit 1
  export PYTHONPATH="$cache/src"
fi
exec .venv/bin/python -c 'from personal_claude_assistant.instances.cli import run; run()' \
  update --repo "$PWD" --quiet "$@" </dev/null
REMOTE
rc=$?
if [ "$rc" -eq 255 ]; then
  echo "No connection (any more). An update that had started goes on; read its result with --status." >&2
fi
exit "$rc"
