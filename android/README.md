# Jarvis companion app (Android)

Kotlin + Jetpack Compose client for the server's app API (`../docs/app-api.md`): pairing, chat with live
updates (SSE), cards and buttons, the web dashboard, status screen, a share target for text/links, location sharing,
notifications (own background connection) and a Health Connect sync. No Google Play services, no analytics. minSdk 29.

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

## Dashboard

The **Dashboard** tab shows the server's web dashboard in a WebView. The app signs it in by itself
(`POST /api/v1/dashboard-session` → one-time `/app-login` link, see `../docs/app-api.md`); the dashboard
master token never reaches the phone. When the session ends (server restart, 7 days, device revoked) the app
signs in again on the next 401, landing on the same page.

- Only pages on the server's own origin open in the tab; other links open in the system browser. JavaScript is
  on (the dashboard uses HTMX), file access and mixed content are off, no JavaScript bridge is exposed.
- Pull down to reload; the back button goes back in the dashboard's history. The page stays loaded while you
  switch tabs.
- Downloads (library files, task reports, PDFs) go through Android's download manager into *Downloads*; tap
  the notification to open them. "Open on Mac" works as in the browser.
- **Unpair** also clears the dashboard cookie.

## Location

The app reports your position itself (it replaces OwnTracks). A foreground service (type location) uses the
platform `LocationManager` — the fused provider on Android 12+ when the phone has one, else network/GPS —
so no Google Play services are needed.

- **Modes** (Status → Location): *Significant* (default; about every 500 m / 15 min, low battery use),
  *Move* (about every 50 m / 1 min, high accuracy, for trips) and *Off*.
- **Upload**: every fix becomes an OwnTracks `location` message posted to `/api/v1/location`. While offline
  the messages wait in a queue on the phone (up to 500, oldest dropped) and are retried with backoff
  (1 min, doubling up to 30 min).
- **Saved places**: the app loads the server's zones (`GET /api/v1/zones`, refreshed every few hours and when
  the Status screen opens) and checks them on every fix (enter inside the radius, leave beyond radius +
  20 %/at least 30 m, fixes worse than ±250 m ignored). Changes are sent as `transition` messages.
- **Pause** stops the service and pauses the server (`/location pause`); **Send now** takes one fix and
  uploads it; **Set this place as home** saves home at the last fix (needs ≤ 15 min old and ±100 m) after
  an in-app confirmation.
- **Start on boot** restarts tracking after a reboot or app update.

Permissions the app asks for on the Status screen: location → **Allow all the time** (background location,
otherwise sharing stops when the app is closed), notifications (Android 13+, for the ongoing "Sharing
location" notification) and the battery-optimisation exemption (so Android doesn't stop the service).

### Retiring OwnTracks

1. Enable `location.enabled` on the server, pick a mode in the app and grant the permissions above.
2. Check that positions arrive: the Status screen shows "uploaded … ago", or ask Jarvis "where am I?".
3. Uninstall OwnTracks. Places defined as OwnTracks regions stay known on the server (as `owntracks`
   zones); save new ones via chat or "Set this place as home". The server keeps accepting both, so you
   can switch back at any time.

## Notifications

Without Google push (FCM) the app keeps the `/events` stream open in the background itself and shows Android
notifications for new Jarvis messages while the chat is not on screen.

- **Who holds the connection**: the location foreground service when location sharing runs (one ongoing
  notification), otherwise a small "Connected to Jarvis" foreground service. It reconnects with backoff
  (2 s doubling to 5 min) and resumes with `Last-Event-ID`, so nothing is missed or shown twice; history from
  before the first connection never turns into notifications.
- **Channels**: *Messages*, *Alerts* (errors, warnings, leave-by reminders; high priority) and *Jobs* (task
  cards), picked from the server's `importance` field. Tune or mute each in Android's notification settings.
- Streaming replies notify once, when finished. Tapping opens the chat at that message. **Reply** sends an
  inline answer (`POST /chat`); up to two card buttons appear as actions (`POST /actions`; `say:` buttons send
  their text). Link buttons stay in the app.
- **Status → Notifications**: switch the background connection off (then you only see messages in the app),
  grant the notification permission (Android 13+). Battery: the socket idles between messages (a ping every
  15 s); grant the battery-optimisation exemption (Location section) so Android doesn't stop it.

## Health (Health Connect)

The app reads Health Connect (on-device, no Google account or Play services needed) and syncs it to the
server (`POST /api/v1/health`, server: `health.enabled: true`, `health.provider: app` or `auto`).

- **Read permissions**: sleep (with stages), heart rate, resting heart rate, steps, exercise, blood oxygen,
  weight and active calories, plus *history* (import data older than 30 days) and *background* reads (sync
  without opening the app) where Health Connect supports them. Nothing is ever written to Health Connect.
  Tapping "why" in the permission dialog shows the app's rationale screen.
- **Sync**: every ~3 h (WorkManager, needs network), when the app opens and with **Sync now**: per-day
  summaries for the last 7 days (sleep total/deep/REM/light/awake + bed/wake time, resting/avg/max HR, steps,
  active kcal, workouts, SpO2 average, weight), the sleep sessions with stages, 5-minute heart-rate averages
  and SpO2 samples since the last sync. Uploads are split into batches; the server stores them idempotently.
- **History import**: once, in 14-day chunks going back (up to 10 years with the history permission, else the
  30 days Health Connect allows); resumable, it continues on the next run after an interruption and stops after
  ~3 months without any data.
- **Status → Health** shows availability (Android 14+ has Health Connect built in; older phones get an install
  link), granted permissions, the last sync and today's summary.
- **Zepp / Amazfit**: in the Zepp app enable Health Connect sync (Profile → Health Connect / third-party
  access) so the watch data reaches Health Connect.

On the server all of it goes into the long-term archive `data/health/health.db` (see `../docs/app-api.md`):
export with `uv run health-export --from 2026-01-01 --format csv` (lands in the library under `health`), ask
Jarvis about trends (`health_query`), or open the dashboard's **Health** page for charts.
