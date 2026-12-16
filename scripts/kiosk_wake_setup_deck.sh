#!/usr/bin/env bash
# Set up the kiosk "Hey Jarvis" wake word on the machine that runs the server (e.g. the Steam Deck).
# Usage: scripts/kiosk_wake_setup_deck.sh <ssh-host> [--apply] [--dir <repo dir on the host>]
# Default is a dry run: the commands are only printed. With --apply they run over SSH.
# Nothing here edits config.yaml or restarts the server; both are printed as reminders.
set -euo pipefail

usage() { echo "usage: $0 <ssh-host> [--apply] [--dir <repo dir on host>]" >&2; exit 2; }

HOST=""; APPLY=0; DIR="~/personal_claude_assistant"
while [ $# -gt 0 ]; do
  case "$1" in
    --apply) APPLY=1 ;;
    --dir) shift; [ $# -gt 0 ] || usage; DIR="$1" ;;
    -*) usage ;;
    *) [ -z "$HOST" ] || usage; HOST="$1" ;;
  esac
  shift
done
[ -n "$HOST" ] || usage

STEPS=(
  "uv sync --extra voice --extra wake"
  "uv run assistant kiosk wake-setup"
)

if [ "$APPLY" -eq 1 ]; then echo "Applying on $HOST (dir $DIR)"; else echo "Dry run for $HOST (add --apply to run). Commands:"; fi
for s in "${STEPS[@]}"; do
  echo "  ssh $HOST 'cd $DIR && $s'"
  if [ "$APPLY" -eq 1 ]; then ssh "$HOST" "cd $DIR && $s"; fi
done

cat <<'MSG'

Next, by hand (not applied by this script):
  1. In config.yaml on that machine set:
       kiosk:
         wake_word:
           enabled: true
  2. Restart the server (e.g. the user service) and reload the kiosk page.
  3. Say "Hey Jarvis": the screen wakes and Jarvis listens until you stop talking.
MSG
