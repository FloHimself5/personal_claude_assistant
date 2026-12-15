# Monitoring: "Jarvis is down" from outside

An alert that runs on the server cannot report the server being down. `scripts/jarvis_watch.py` (stdlib only)
runs on **another machine** (the laptop, a Pi, any always-on box on the tailnet) and polls the server's
`GET /healthz` every minute.

## What the server answers

`GET <public_url>/healthz` (no auth, at the server root, not under `/api/v1`):

| Answer | Meaning |
|---|---|
| `{"ok": true, "ready": true}` | process up and the agent is wired |
| `{"ok": true, "ready": false}` | process up, agent not ready yet (starting) |
| `/healthz?ready=1` | same body, but HTTP 503 until `ready` (use `--require-ready`) |

On Linux, `Type=notify` + `WatchdogSec` (util/sdnotify.py) restarts a hung process: the watchdog ping is
skipped while the event loop is starved, so systemd kills and restarts it. The external watchdog covers
what systemd cannot: the machine off, asleep, off the tailnet, or the service failing to restart.

## The script

Edge-triggered: after `--failures` (default 3) consecutive failed checks it alerts once, then stays quiet;
when the server answers again it sends one recovery message. State is kept in `~/.cache/jarvis_watch.json`.

Sinks (any combination; one failing sink never blocks the others):

- macOS notification (`osascript`, only on macOS; `--no-macos` to disable)
- ntfy-compatible HTTP POST to a topic URL: `--ntfy-url` or `JARVIS_WATCH_NTFY_URL` (optional bearer token in
  `JARVIS_WATCH_NTFY_TOKEN`). Self-hosted ntfy or any service that accepts a plain POST body works.
- generic webhook: JSON `{"title", "message", "status": "down"|"up"}` to `--webhook-url` /
  `JARVIS_WATCH_WEBHOOK_URL`

Sink URLs may contain a secret topic name: they are never printed or logged (only the server host is).
Keep them in environment variables or a git-ignored config file, not in the repo.

```
python3 scripts/jarvis_watch.py --server https://<host>.<tailnet>.ts.net --failures 3 \
    [--ntfy-url https://<ntfy-host>/<topic>] [--webhook-url https://<hook-host>/<path>] [--require-ready]
python3 scripts/jarvis_watch.py --config ~/.config/jarvis_watch.json     # keys: server, ntfy_url, webhook_url, failures
python3 scripts/jarvis_watch.py --server ... --loop 60                   # poll by itself, no timer needed
```

Without `--loop` one run is one check, meant for a timer firing every minute.

## Example: systemd timer (Linux)

`~/.config/systemd/user/jarvis-watch.service`:

```
[Service]
Type=oneshot
EnvironmentFile=%h/.config/jarvis_watch.env   # JARVIS_WATCH_SERVER=..., JARVIS_WATCH_NTFY_URL=...
ExecStart=/usr/bin/python3 <repo>/scripts/jarvis_watch.py
```

`~/.config/systemd/user/jarvis-watch.timer`:

```
[Timer]
OnBootSec=1min
OnUnitActiveSec=1min
[Install]
WantedBy=timers.target
```

`systemctl --user enable --now jarvis-watch.timer`

## Example: launchd (macOS)

`~/Library/LaunchAgents/jarvis-watch.plist`:

```
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>jarvis-watch</string>
  <key>ProgramArguments</key><array>
    <string>/usr/bin/python3</string>
    <string><repo>/scripts/jarvis_watch.py</string>
    <string>--config</string><string>/Users/<you>/.config/jarvis_watch.json</string>
  </array>
  <key>StartInterval</key><integer>60</integer>
  <key>RunAtLoad</key><true/>
</dict></plist>
```

`launchctl load ~/Library/LaunchAgents/jarvis-watch.plist`

A laptop that sleeps does not poll; for always-on coverage run the script on a second always-on box too.

## On the phone

The Android app shows a slim "Jarvis server not reachable - last seen HH:MM - Retry" pill when the VPN is up but
`/healthz` does not answer for 20 s (the "needs Tailscale" pill still covers the no-VPN case). Cached screens
keep working and the outbox keeps queueing; it flushes when the link returns.
