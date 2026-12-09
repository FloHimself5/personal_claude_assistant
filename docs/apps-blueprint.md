# App blueprints: macOS, Windows, Linux, Android

Status: macOS app built (`scripts/install_desktop_app.py`). Everything else here is a plan.

## 1. Shared design

All apps are **thin clients over the bot's dashboard** (FastAPI, `dashboard/`). The bot stays the single
source of truth; apps never read the SQLite database directly.

```
             ┌──────────── bot host (runs `assistant`) ────────────┐
             │  Discord channel · agents · SQLite · dashboard API   │
             └──────────────▲───────────────────────▲──────────────┘
                 localhost  │                       │  remote path (§2)
      ┌─────────────────────┴───┐       ┌───────────┴────────────────────┐
      │ desktop app (same host) │       │ phone / other computer          │
      │ macOS · Windows · Linux │       │ Android app / PWA / desktop app │
      └─────────────────────────┘       └────────────────────────────────┘
```

Two app modes, same code:
- **Host mode** – the app runs on the bot's machine: checks `/healthz`, starts the bot if needed, opens the
  dashboard (what the macOS app does today).
- **Client mode** – the app connects to a bot on another machine (URL + token in the app's settings); never
  starts a bot.

### Prerequisites in the bot (do these first, they serve every platform)
1. **JSON API** next to the HTML fragments: `/api/v1/{plan,glance,usage,tasks,todos,health}` + the existing
   actions as `POST /api/v1/...`. Native clients and widgets need data, not HTML.
2. **Token auth for API clients** via `Authorization: Bearer <token>` (cookie stays for the web UI). Allow
   several named device tokens (`data/tokens.json`: name, hash, created, last_used) so a lost phone can be
   revoked alone. `/settings/devices` page to add/revoke; adding shows a QR code with URL + token for pairing.
3. **Notification fan-out** (`notify/`): one function the bot calls for reminders, plan alerts and finished
   tasks; backends: Discord (now), ntfy (§4), Web Push (PWA). Users pick per event type in config.
4. **Cross-platform single-instance lock**: `core/instance.py` uses `fcntl` (macOS/Linux). Switch to the
   `filelock` package (works on Windows too).
5. **Bot service per OS** (Phase 5 of PLAN.md): launchd (macOS), systemd `--user` (Linux), Task Scheduler
   (Windows). With the bot always running, apps only open the UI.

## 2. Reaching the bot from another device

| Path | Setup | Notes |
|---|---|---|
| Same machine | none | Host mode. |
| Tailscale / other private network | app on each device | Nothing public; simplest secure option for full access. |
| Cloudflare Tunnel + Access | domain + one-time config on the host | HTTPS URL, email-code login; works in any browser. Needed for a PWA without a VPN. |
| Push-only (Discord, ntfy) | none / ntfy app | Phone gets status and alerts without reaching the host at all (current Android solution). |

Rule: the dashboard stays bound to `127.0.0.1`; remote paths are added in front of it, never by binding to
`0.0.0.0` on an open network.

## 3. Desktop: Windows and Linux (reuse the macOS app)

`desktop.py` (pywebview) is already cross-platform; what differs is packaging, starting the bot, and icons.

| Topic | macOS (done) | Windows | Linux |
|---|---|---|---|
| Web view backend | WKWebView | WebView2 (Edge, preinstalled on Win 10/11) | WebKitGTK (`gir1.2-webkit2-4.1`) or Qt (`pywebview[qt]`) |
| Install script | `.app` bundle in `~/Applications` + Desktop alias | Start-menu + Desktop `.lnk` (via `pywin32` or a PowerShell `WScript.Shell` snippet) pointing to `pythonw.exe -m personal_claude_assistant.desktop` | `.desktop` file in `~/.local/share/applications` + icon in `~/.local/share/icons` |
| Icon | `.icns` (Pillow + `iconutil`) | `.ico` (Pillow writes it directly) | PNG 256×256 |
| Start the bot | `Popen([...], start_new_session=True)` | `Popen(..., creationflags=CREATE_NO_WINDOW \| DETACHED_PROCESS)` | same as macOS |
| Autostart (optional) | launchd agent | Task Scheduler "at log on" | systemd `--user` unit |
| Single binary (optional) | not needed | PyInstaller `--windowed` exe if Python shouldn't be required | AppImage via PyInstaller if needed |

Plan:
1. Refactor `scripts/install_desktop_app.py` into `installers/{macos,windows,linux}.py` behind one CLI
   (`uv run python -m personal_claude_assistant.install_app`), sharing icon drawing.
2. Replace `fcntl` lock with `filelock`; use `pathlib` everywhere; no shell scripts on Windows.
3. Add a small **settings screen** in the app (pywebview window with a local HTML form): mode host/client,
   bot URL, token (client mode; stored in the OS keychain via `keyring`).
4. Optional **tray icon** (pystray) with plan usage %, running tasks, "Open dashboard", "Quit bot".
5. Test matrix: GitHub Actions `windows-latest` / `ubuntu-latest` running unit tests + an import check of
   pywebview (no GUI).

Effort: Windows ≈ 1–2 sessions, Linux ≈ 1 session (after step 2 of the prerequisites).

## 4. Android

Today: Discord `#dashboard` board + alerts (zero setup). Upgrade path, cheapest first:

### Stage A – push notifications without Discord: ntfy (small)
- Bot publishes alerts/reminders to an ntfy topic (`https://ntfy.sh/<random-topic>` or a self-hosted ntfy).
- Phone: ntfy app from F-Droid/Play Store, subscribe to the topic. Supports priorities, action buttons
  (e.g. "Done" → HTTP call back to the bot if reachable).
- Use a long random topic name (it's the only secret on the public server) or self-host with auth.

### Stage B – the dashboard as an installable web app (PWA) (medium)
- Add `manifest.webmanifest`, icons and a minimal service worker to `dashboard/static/`; layout is already
  responsive. Chrome on Android → "Install app" → home-screen icon, own window, no browser UI.
- Needs HTTPS reachability (§2: Tailscale or Cloudflare Tunnel). Web Push for notifications (VAPID keys,
  `pywebpush`) replaces ntfy if wanted.

### Stage C – native Android app (large, only if A+B aren't enough)
- Kotlin + Jetpack Compose; screens: Plan usage, Today, Tasks (with approve/deny buttons), Todos (add/done),
  Settings (pair via QR code from `/settings/devices`).
- Data via the JSON API (§1.1) with a device token; background refresh with WorkManager; home-screen
  **widget** (Glance API) showing plan usage % and the next deadline.
- Notifications: ntfy's UnifiedPush or FCM (FCM needs a Firebase project).
- Still needs a path to the bot (§2) for live data and actions.
- Distribution: sideloaded APK (free) or Play Console (one-time fee).
- Effort: several sessions; build with Android Studio; CI build of the APK with GitHub Actions.

## 5. Suggested order
1. Bot prerequisites 1–4 (JSON API, device tokens, notify fan-out, `filelock`).
2. Linux + Windows desktop installers (small, reuse `desktop.py`).
3. Android Stage A (ntfy) – notifications off Discord.
4. Remote path decision (Tailscale vs. Cloudflare) → Android Stage B (PWA).
5. Android Stage C only if a widget/native feel is still wanted.

## 6. Open decisions
- Remote path for full phone access: Tailscale or Cloudflare Tunnel (or stay push-only).
- Notifications: keep Discord, add ntfy, or move to Web Push / native.
- Will a second machine ever **host** the bot (e.g. the Windows PC), or only view it? Hosting elsewhere means
  moving agents, MCP servers and keychain secrets too.
