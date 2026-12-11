#!/usr/bin/env bash
# Create/boot the "jarvis-shots" emulator (Pixel 8-like), set it up for clean screenshots and install the debug APK.
# Uses the system image already installed in the SDK (no cmdline-tools needed). Prints the emulator serial.
#   scripts/screenshots/avd.sh [--headless] [--wipe]
set -euo pipefail
cd "$(dirname "$0")/../.."
SDK="${ANDROID_SDK_ROOT:-$HOME/Library/Android/sdk}"
ADB="$SDK/platform-tools/adb"; EMU="$SDK/emulator/emulator"
AVD=jarvis-shots; PORT=5580; SERIAL="emulator-$PORT"
APK=android/app/build/outputs/apk/debug/app-debug.apk
HEADLESS=""; WIPE=""
for a in "$@"; do case $a in --headless) HEADLESS="-no-window";; --wipe) WIPE="-wipe-data";; esac; done

if ! "$EMU" -list-avds | grep -qx "$AVD"; then
  IMG=$(cd "$SDK" && ls -d system-images/android-*/google_apis*/arm64-v8a | sort -V | tail -1)
  mkdir -p "$HOME/.android/avd/$AVD.avd"
  cat > "$HOME/.android/avd/$AVD.ini" <<INI
avd.ini.encoding=UTF-8
path=$HOME/.android/avd/$AVD.avd
path.rel=avd/$AVD.avd
target=$(echo "$IMG" | cut -d/ -f2)
INI
  cat > "$HOME/.android/avd/$AVD.avd/config.ini" <<INI
AvdId=$AVD
avd.ini.displayname=$AVD
PlayStore.enabled=false
abi.type=arm64-v8a
hw.cpu.arch=arm64
hw.device.name=pixel_8
hw.lcd.width=1080
hw.lcd.height=2400
hw.lcd.density=420
hw.cpu.ncore=4
hw.ramSize=4096
hw.keyboard=yes
hw.gpu.enabled=yes
hw.gpu.mode=auto
hw.sdCard=no
disk.dataPartition.size=8G
fastboot.forceColdBoot=no
fastboot.forceFastBoot=yes
image.sysdir.1=$IMG/
tag.id=google_apis
tag.display=Google APIs
INI
  WIPE="-wipe-data"
fi

if ! "$ADB" devices | grep -q "^$SERIAL"; then
  # first boot: cold; afterwards the snapshot "shots" is used when it exists
  SNAP="-snapshot shots"; [ -n "$WIPE" ] && SNAP="-no-snapshot-load"
  nohup "$EMU" -avd "$AVD" -port "$PORT" $HEADLESS $WIPE $SNAP -no-audio -no-boot-anim -gpu host \
    >/tmp/jarvis-shots-emu.log 2>&1 &
fi
"$ADB" -s "$SERIAL" wait-for-device
until [ "$("$ADB" -s "$SERIAL" shell getprop sys.boot_completed | tr -d '\r')" = 1 ]; do sleep 2; done

A() { "$ADB" -s "$SERIAL" "$@"; }
A shell cmd uimode night yes
A shell settings put global sysui_demo_allowed 1
A shell settings put system accelerometer_rotation 0
A shell settings put global window_animation_scale 0
A shell settings put global transition_animation_scale 0
A shell settings put global animator_duration_scale 0
A shell settings put system time_12_24 24
demo() { A shell am broadcast -a com.android.systemui.demo -e command "$@" >/dev/null; }
demo enter
demo clock -e hhmm 0941
demo battery -e level 100 -e plugged false
demo network -e wifi show -e level 4 -e fully true
demo network -e mobile hide
demo notifications -e visible false
demo status -e bluetooth hide
# plain dark wallpaper
python3 - <<'PY'
import struct, zlib, pathlib
w = h = 16
raw = b"".join(b"\x00" + b"\x16\x1a\x22" * w for _ in range(h))
def ch(t, d): return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d))
png = b"\x89PNG\r\n\x1a\n" + ch(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)) + ch(b"IDAT", zlib.compress(raw)) + ch(b"IEND", b"")
pathlib.Path("/tmp/jarvis-wall.png").write_bytes(png)
PY
A push /tmp/jarvis-wall.png /sdcard/wall.png >/dev/null
A shell cmd wallpaper set-wallpaper /sdcard/wall.png >/dev/null 2>&1 || A shell am broadcast -a android.intent.action.SET_WALLPAPER >/dev/null || true

[ -f "$APK" ] || (cd android && ./gradlew :app:assembleDebug -q)
A install -r -g "$APK" >/dev/null
A reverse tcp:8799 tcp:8799 >/dev/null
echo "$SERIAL ready"
