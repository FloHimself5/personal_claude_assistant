# Jarvis companion app (Android)

Kotlin + Jetpack Compose client for the server's app API (`../docs/app-api.md`): pairing, chat with live
updates (SSE), cards and buttons, status screen and a share target for text/links. No Google Play services,
no analytics. minSdk 29.

## Build

Needs the Android SDK (platform 37) and JDK 17+ (Android Studio's bundled JBR works).

```sh
cd android
echo "sdk.dir=$HOME/Library/Android/sdk" > local.properties   # or set ANDROID_HOME
JAVA_HOME="/Applications/Android Studio.app/Contents/jbr/Contents/Home" ./gradlew assembleDebug testDebugUnitTest
```

The APK lands in `app/build/outputs/apk/debug/app-debug.apk`.

## Install

Enable USB debugging on the phone, connect it, then:

```sh
adb install -r app/build/outputs/apk/debug/app-debug.apk
```

## Pairing

1. Enable the app API on the server (`app.enabled: true`) and make sure the phone is on the tailnet
   (Tailscale app connected).
2. On the server run `/app pair` in Discord or `uv run app-pair`.
3. In the app tap **Scan QR code** and scan it. Alternatives: open the `jarvis://pair?url=…&code=…` link on
   the phone, or enter the server URL and code by hand.

The bearer token is stored encrypted with a key in the Android Keystore and is excluded from backups.
**Status → Unpair** deletes it from the phone; revoke it on the server too (`/app revoke <name>`).

## Sharing

Share text or a link from any app to **Jarvis** and it is sent as a chat message. File sharing comes later.
