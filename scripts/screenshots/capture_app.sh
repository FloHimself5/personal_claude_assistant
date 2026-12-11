#!/usr/bin/env bash
# Run all Maestro flows against the emulator and collect PNGs/video in build/screens/raw/.
#   scripts/screenshots/capture_app.sh [flow ...]      (default: all except pair/demo video)
set -euo pipefail
cd "$(dirname "$0")/../.."
SERIAL="${ANDROID_SERIAL:-emulator-5580}"; RAW=build/screens/raw; RUN=build/screens/.run
mkdir -p "$RAW"; rm -rf "$RUN"
flows=("$@"); [ ${#flows[@]} -eq 0 ] && flows=(chat today home kitchen learn tools widgets)
for f in "${flows[@]}"; do
  echo "== $f"
  maestro --device "$SERIAL" test --test-output-dir "$RUN/$f" "scripts/screenshots/flows/$f.yaml" 2>&1 | grep -E "FAILED|Error|error" || true
  find "$RUN/$f" -path '*takeScreenshot*' -name '*.png' -exec cp {} "$RAW/" \;
done
