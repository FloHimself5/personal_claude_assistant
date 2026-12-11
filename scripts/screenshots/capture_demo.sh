#!/usr/bin/env bash
# Record the demo video: screenrecord on the emulator while the Maestro "demo" flow types a question.
# Output: build/screens/raw/demo.mp4
set -euo pipefail
cd "$(dirname "$0")/../.."
ADB="${ANDROID_SDK_ROOT:-$HOME/Library/Android/sdk}/platform-tools/adb"; S="${ANDROID_SERIAL:-emulator-5580}"
mkdir -p build/screens/raw
"$ADB" -s "$S" shell rm -f /sdcard/demo.mp4
"$ADB" -s "$S" shell screenrecord --time-limit 12 --bit-rate 6000000 /sdcard/demo.mp4 &
REC=$!
sleep 1
maestro --device "$S" test --test-output-dir build/screens/.run/demo scripts/screenshots/flows/demo.yaml >/dev/null 2>&1 || echo "demo flow failed" >&2
wait "$REC" || true
sleep 1
"$ADB" -s "$S" pull /sdcard/demo.mp4 build/screens/raw/demo.mp4 >/dev/null
