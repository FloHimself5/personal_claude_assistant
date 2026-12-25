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

## Install it for good

```
python3 scripts/jarvis_watch.py install --dry-run --server https://<host>.<tailnet>.ts.net --require-ready
python3 scripts/jarvis_watch.py install --server https://<host>.<tailnet>.ts.net --require-ready
python3 scripts/jarvis_watch.py uninstall            # --dry-run works here too
```

This makes it a service of your user that starts at login and is restarted when it stops: a LaunchAgent
(`com.jarvis-watch`, log `~/Library/Logs/jarvis-watch.log`) on macOS, the systemd user unit
`jarvis-watch.service` on Linux (without a login session: `loginctl enable-linger $USER` once). `--dry-run` shows
every file and command and changes nothing.

- It checks every 60 s (`--loop SECONDS` for another interval).
- The settings, also those from the environment, go to `~/.config/jarvis_watch.json`, readable only by you. Running
  `install` again keeps them; a flag changes that one setting.
- The service runs a copy of the script in `~/.local/share/jarvis-watch/` (macOS does not let services read
  `~/Documents`). Run `install` again after an update of the script.
- On Linux pass `--ntfy-url` or `--webhook-url`: there is no desktop notification.
- A watchdog you started by hand keeps running and would alert a second time; `install` prints how to stop it.

A laptop that sleeps does not poll; for always-on coverage run the script on a second always-on box too.

## What the server tells by itself

The `power` feature (`power:` in `config.yaml`, on by default, admin instance only):

- **On battery** (Linux, `/sys/class/power_supply`): after `battery_notice_minutes` (5) without the charger one
  notice, at `low_percent` (30) one urgent notice that also comes during quiet hours, and one when power is back.
  Machines without a battery do nothing; batteries of mice and controllers are ignored. For a server on a laptop that
  is unplugged on purpose set `enabled: false`.
- **After an outage**: "I was offline from X to Y" about 2 minutes after the start when the gap was longer than
  `outage_notice_minutes` (15; 0 = off). An ordinary restart is not mentioned, nor is a sleep from which the
  machine woke up without a restart.

What was missed meanwhile: [platforms.md](platforms.md), "Backup and smoke test".

## On the phone

The Android app shows a slim "Jarvis server not reachable - last seen HH:MM - Retry" pill when the VPN is up but
`/healthz` does not answer for 20 s (the "needs Tailscale" pill still covers the no-VPN case). Cached screens
keep working and the outbox keeps queueing; it flushes when the link returns.
