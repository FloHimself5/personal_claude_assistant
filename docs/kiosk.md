# Kiosk page (shared display)

A kiosk is a full-screen browser page served by the Jarvis server at `/kiosk`. The server restricts what the
kiosk token may do (docs/app-api.md "Kiosk"); the page itself holds no secrets and makes no external requests
(strict CSP, same-origin only).

## Pair a kiosk
1. On the server: `uv run assistant kiosk create <name>` prints a one-time code (and QR code).
2. Open `https://<your-server>/kiosk` (or `http://127.0.0.1:<dashboard port>/kiosk` on the server itself;
   behind `tailscale serve` use the tailnet URL).
3. Enter the code. The page stores the kiosk token in the browser's localStorage. Revoke with
   `uv run assistant kiosk revoke <name>`; the page then shows "not paired" again.

The page shows `ready` / `server not ready` / `server not reachable`, a plain chat box and the language switch
(`?lang=de|en`, remembered). Voice upload, glance (`GET /api/v1/kiosk/glance`), timers and the final UI are
client work on top of the server pieces.

## Browser in kiosk mode (Linux)
- Chromium: `chromium --kiosk --noerrdialogs --disable-infobars --autoplay-policy=no-user-gesture-required --user-data-dir=$HOME/.kiosk-profile https://<server>/kiosk`
- Firefox: `firefox --kiosk --private-window https://<server>/kiosk` (a private window forgets the token; use a
  normal profile to stay paired).
- Microphone: allow it once for the page origin; plain `http://` works only on loopback.
