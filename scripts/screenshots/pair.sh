#!/usr/bin/env bash
# Pair the emulator app with the running demo (fresh one-time code, deep link). Usage: pair.sh [serial]
set -euo pipefail
cd "$(dirname "$0")/../.."
ADB="${ANDROID_SDK_ROOT:-$HOME/Library/Android/sdk}/platform-tools/adb"; S="${1:-emulator-5580}"
export JARVIS_ROOT="${JARVIS_DEMO_ROOT:-$HOME/Jarvis-demo}" JARVIS_HOME="${JARVIS_DEMO_ROOT:-$HOME/Jarvis-demo}/instances/demo"
LINK=$(uv run app-pair 2>/dev/null | grep -o 'jarvis://pair?[^` ]*' | head -1)
# Android 17+ blocks app traffic to private LAN addresses (10.0.2.2) without a local-network grant; loopback via
# adb reverse is not affected, so the app is paired against http://127.0.0.1:8799.
"$ADB" -s "$S" reverse tcp:8799 tcp:8799 >/dev/null
LINK="${LINK//10.0.2.2/127.0.0.1}"
"$ADB" -s "$S" shell am force-stop io.github.jarvis.companion
"$ADB" -s "$S" shell am start -a android.intent.action.VIEW -d "'$LINK'" io.github.jarvis.companion >/dev/null
