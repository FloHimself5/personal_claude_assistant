#!/bin/sh
# Container entry point. Commands:
#   run (default)   create the instance on first start, then run the assistant
#   init            only create /data/instances/<name> from the templates
#   login           sign the Claude Code CLI in (subscription); the login is kept in the home volume
#   pair            print a one-time pairing QR code for the phone app
#   <anything else> is executed as is (claude auth status, jarvis-instances list, sh, …)
set -eu

NAME="${JARVIS_INSTANCE:-main}"
PORT="${JARVIS_PORT:-8787}"
ROOT="${JARVIS_ROOT:-/data}"
INSTANCE_DIR="$ROOT/instances/$NAME"

init() {
    if [ -d "$INSTANCE_DIR" ]; then
        return 0
    fi
    if [ ! -w "$ROOT" ]; then
        echo "jarvis: $ROOT is not writable for uid $(id -u); fix the volume's owner (chown) and retry" >&2
        exit 1
    fi
    jarvis-instances new "$NAME" --no-service --port "$PORT" >/dev/null
    echo "jarvis: created $INSTANCE_DIR from the templates."
    echo "jarvis: edit .env (DISCORD_TOKEN, or switch Discord off and the app on) and config.yaml there,"
    echo "jarvis: sign in once with 'docker compose run --rm jarvis login', then start the container again."
}

case "${1:-run}" in
run)
    shift || true
    init
    exec assistant --instance "$NAME" "$@"
    ;;
init)
    init
    ;;
login)
    exec claude auth login
    ;;
pair)
    export JARVIS_HOME="$INSTANCE_DIR"
    cd "$INSTANCE_DIR"
    exec app-pair
    ;;
*)
    exec "$@"
    ;;
esac
