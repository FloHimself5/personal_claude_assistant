#!/usr/bin/env bash
# Regenerate every README image from the fictional demo: seed -> emulator -> pair -> capture -> dashboard -> compose.
#   scripts/screenshots/make_screens.sh [--no-widgets]
# Needs: the "jarvis-shots" AVD (avd.sh creates it), maestro, playwright (uv), pillow (uv), oxipng, pngquant, gifski,
# ffmpeg. Never touches real instances or physical phones (emulator-5580 only).
set -euo pipefail
cd "$(dirname "$0")/../.."
export ANDROID_SERIAL=emulator-5580
HERE=scripts/screenshots

pkill -f "assistant --instance demo" 2>/dev/null || true; sleep 2
mkdir -p build
(nohup "$HERE/run_demo.sh" >build/demo-server.log 2>&1 &)            # seeds, then serves on :8799
until curl -fsS http://127.0.0.1:8799/healthz >/dev/null 2>&1; do sleep 2; done
"$HERE/avd.sh" --headless
"$HERE/pair.sh" "$ANDROID_SERIAL"; sleep 8
"$HERE/capture_app.sh" chat today home kitchen learn tools
[ "${1:-}" = "--no-widgets" ] || python3 "$HERE/widgets.py" "$ANDROID_SERIAL"
uv run --with playwright python "$HERE/capture_dashboard.py"
"$HERE/capture_demo.sh"
uv run --with pillow python "$HERE/compose.py"
pkill -f "assistant --instance demo" 2>/dev/null || true
echo "done: docs/images/"
