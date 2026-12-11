#!/usr/bin/env bash
# Record the demo video on the emulator: type a question into the chat, the canned answer and a route card appear.
# The chat is reset to its seeded state first. Output: build/screens/raw/demo.mp4 (+ demo-end.png)
set -euo pipefail
cd "$(dirname "$0")/../.."
ADB="${ANDROID_SDK_ROOT:-$HOME/Library/Android/sdk}/platform-tools/adb"; S="${ANDROID_SERIAL:-emulator-5580}"
A() { "$ADB" -s "$S" "$@"; }
mkdir -p build/screens/raw
# reset the chat to the seeded state (drop messages from earlier takes), then restart the app
ROOT="${JARVIS_DEMO_ROOT:-$HOME/Jarvis-demo}/instances/demo/data"
if [ -f "$ROOT/seed_last_msg" ]; then
  sqlite3 "$ROOT/app.db" "DELETE FROM app_messages WHERE id > $(cat "$ROOT/seed_last_msg"); DELETE FROM app_events;"
fi
# open the app at the bottom of the history and wait until it is connected (not recorded)
maestro --device "$S" test --test-output-dir build/screens/.run/demo scripts/screenshots/flows/demo.yaml \
  >/dev/null 2>&1 || echo "demo prep flow failed" >&2

A shell rm -f /sdcard/demo.mp4
A shell screenrecord --time-limit 14 --bit-rate 6000000 /sdcard/demo.mp4 &
REC=$!
sleep 1.5
A shell input tap 540 2097                       # the message field
sleep 0.8
for w in When should I leave for the design sync; do
  for ((i = 0; i < ${#w}; i++)); do A shell input text "${w:$i:1}"; sleep 0.05; done
  A shell input keyevent KEYCODE_SPACE; sleep 0.08
done
sleep 0.6
A shell input keyevent KEYCODE_BACK              # hide the keyboard
sleep 0.6
A shell input tap 995 2060                       # send (the two-line field sits a bit higher)
sleep 5
A shell input swipe 540 1700 540 1100 500        # scroll to the new route card
wait "$REC" || true
sleep 1
A pull /sdcard/demo.mp4 build/screens/raw/demo.mp4 >/dev/null
A exec-out screencap -p > build/screens/raw/demo-end.png
