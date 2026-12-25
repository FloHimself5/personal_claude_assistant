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
# Read by bash on the server; a function, so that a connection lost while it is sent runs nothing.
# A server from before this command existed gets the updater's code from origin/main into a temporary folder;
# neither its checkout nor its git refs change by that. Without internet the last update's own copy is used.
ssh -o ConnectTimeout=20 -o ServerAliveInterval=15 -o ServerAliveCountMax=4 "$HOST" "bash -s -- $QUOTED" <<'REMOTE'
set -u
bring_updater() {
  local objects url saved part=src/personal_claude_assistant
  tmp="$(mktemp -d)" || return 1
  trap 'rm -rf "$tmp"' EXIT
  if objects="$(cd "$(git rev-parse --git-path objects)" && pwd)" && url="$(git remote get-url origin)" &&
    git init --quiet --bare "$tmp/git" && mkdir -p "$tmp/git/objects/info" &&
    printf '%s\n' "$objects" >"$tmp/git/objects/info/alternates" &&
    { [ ! -f "$objects/../shallow" ] || cp "$objects/../shallow" "$tmp/git/shallow"; } &&
    git --git-dir="$tmp/git" fetch --quiet --no-tags "$url" +refs/heads/main:refs/heads/main </dev/null; then
    git --git-dir="$tmp/git" archive main "$part" | tar -x -C "$tmp" || return 1
    [ -f "$tmp/$part/instances/update/cli.py" ] ||
      { echo "origin/main has no updater yet: push it first" >&2; return 1; }
    export PYTHONPATH="$tmp/src"
    return 0
  fi
  saved="$(ls -1dr "${JARVIS_ROOT:-$HOME/Jarvis}"/updates/*-*/code 2>/dev/null | head -n 1)"
  [ -n "$saved" ] || { echo "git fetch failed" >&2; return 1; }
  echo "git fetch failed: using the last update's copy of the updater" >&2
  export PYTHONPATH="$saved"
}
main() {
  local dir="$1"; shift
  case "$dir" in "~") dir="$HOME" ;; "~/"*) dir="$HOME/${dir#"~/"}" ;; esac
  cd "$dir" 2>/dev/null || { echo "no folder $dir on the server (--dir)" >&2; exit 2; }
  [ -x .venv/bin/python ] || { echo "no .venv in $dir: is this the checkout?" >&2; exit 2; }
  export PYTHONDONTWRITEBYTECODE=1
  [ -f src/personal_claude_assistant/instances/update/cli.py ] || bring_updater || exit 1
  .venv/bin/python -c 'from personal_claude_assistant.instances.cli import run; run()' \
    update --repo "$PWD" --quiet "$@" </dev/null
  exit $?
}
main "$@"
REMOTE
rc=$?
if [ "$rc" -eq 255 ]; then
  echo "No connection (any more). An update that had started goes on; read its result with --status." >&2
fi
exit "$rc"
