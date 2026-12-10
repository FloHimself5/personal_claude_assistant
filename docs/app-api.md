# Companion app API (`/api/v1`)

JSON API for the Android companion app. It runs on the dashboard server (default `127.0.0.1:8787`) and is
reached over the tailnet through `tailscale serve` at `dashboard.public_url`. Enable it with `app.enabled: true`
(see `config.example.yaml`). The app is a regular chat channel named `app`: messages go through the same
router as Discord messages (allowlist, `/commands`, one turn at a time per conversation).

All paths below are relative to `<public_url>/api/v1`.

## Pairing

1. On the server: `/app pair` in Discord (posts a QR code image plus the code as text) or `uv run app-pair`
   (prints the QR code in the terminal). A code is 8 characters (`A-Z` without `I`/`O`, `2-9`), one-time, and
   valid for 10 minutes. The QR code encodes:

   ```
   jarvis://pair?url=<url-encoded public_url>&code=<code>
   ```

2. The app calls `POST /pair` with `{"code": "<code>", "device_name": "Pixel 9"}` (case and `-`/spaces in the
   code are ignored). Response:

   ```json
   {"token": "<long random token>", "device": {"name": "Pixel 9"}, "user": "<owner id>"}
   ```

   The token is shown only once; the server stores only its SHA-256 hash. A device name that is already taken
   gets a suffix (`Pixel 9 (2)`). Wrong, used or expired codes → `401`.

Manage devices: `/app devices`, `/app revoke <name>` (Discord), or `uv run app-pair --list` /
`--revoke <name>`. Pairing and revoking are refused from the app itself.

## Authentication and limits

Every endpoint except `POST /pair` and `GET /files/…` needs `Authorization: Bearer <token>`.

| Status | Meaning |
|---|---|
| 401 | missing, unknown or revoked token (`WWW-Authenticate: Bearer`) |
| 403 | the device was paired for a different owner (config changed) |
| 413 | body too large |
| 429 | rate limited (`Retry-After: 60`) |
| 503 | the assistant is starting or stopping (chat, actions, upload) |

Limits: `app.rate_per_minute` requests per device (default 120); `POST /pair` 10/min overall; after 30 failed
token checks in a minute every bearer request gets `429` for the rest of that minute. Body caps: 4 KB for
`/pair` and `/actions`, 64 KB for `/chat`, `location.max_body_kb` for `/location`, `app.max_upload_mb` for
`/upload` (multipart; `Content-Length` required).

Errors are JSON: `{"detail": "<text>"}`.

## Endpoints

### `GET /status`

```json
{"ok": true, "name": "jarvis", "version": "0.1.0", "user": "<owner id>", "device": "Pixel 9",
 "ready": true, "features": {"chat": true, "upload": true, "location": false, "streaming": true}}
```

`ready` is false while the assistant is starting or stopping. `upload` needs `media.enabled`, `location` needs
`location.enabled`.

### `POST /chat`

Body: `{"text": "...", "client_msg_id": "<uuid>"}` (`text` 1–16000 chars; `client_msg_id` optional, ≤ 100
chars). Returns `{"message": <Message>}` (the stored user message) at once; the reply arrives as events.
Repeating a `client_msg_id` returns the stored message without sending it again (safe retries).
Text starting with `/` is a command (`/status`, `/new`, `/todos`, …) like in Discord.

### `GET /events` (server-sent events)

`text/event-stream` for the user's chat (shared by all the user's devices). Resume with the standard
`Last-Event-ID` header (or `?last_event_id=N`): events after that id are replayed first, then live ones follow.
The server keeps the last `app.keep_events` (200) events. A `: ping` comment comes every 15 s.

```
id: 17
event: message.created
data: {"id": "9", "role": "assistant", "text": "...", ...}
```

| Event | `data` | Has `id` |
|---|---|---|
| `message.created` | Message (user messages from any device, assistant replies, cards) | yes |
| `message.edited` | Message, full new state (streaming updates, buttons closed) | yes |
| `message.deleted` | `{"id": "9"}` | yes |
| `typing` | `{"active": true \| false}` (assistant is working) | no (not replayed) |
| `reset` | `{}`: the resume point is older than the kept events; reload `/messages` | no |

Streaming: a long reply is posted early and then edited about every 1.2 s, with ` ▌` at the end while it is
still being written; the last `message.edited` holds the final text. Short replies come as one
`message.created`.

Polling alternative: `GET /events?stream=0` (with `Last-Event-ID` / `last_event_id`) returns
`{"events": [{"id", "type", "data", "ts"}], "reset": bool}` and closes.

### Message object

```json
{
  "id": "9", "role": "user | assistant", "text": "fallback text (markdown)",
  "created": 1765370000.0, "edited": null, "client_msg_id": null, "reply_to": "8",
  "card": null,
  "actions": [{"label": "Later", "action_id": "Later"}],
  "actions_open": true,
  "files": [{"id": "abc", "name": "report.pdf", "size": 12345, "url": "/api/v1/files/abc?exp=…&sig=…"}]
}
```

`card` (optional rich layout; `text` is always the full fallback):

```json
{"title": "...", "subtitle": "...", "accent": "default | attention | ok | error",
 "sections": [{"heading": "...", "lines": ["..."]}],
 "buttons": [{"label": "Approve", "action_id": "approve", "url": ""},
             {"label": "Open report", "action_id": "", "url": "https://…"}],
 "footer": "..."}
```

Buttons: card buttons with a `url` are links (open in the browser, no API call). Other card buttons and the
`actions` list call `POST /actions`. Show buttons only while `actions_open` is true. An `action_id` starting
with `say:` sends the rest as the user's own message. User messages with uploads list
`files: [{"name", "size", "content_type"}]` (no URL).

### `POST /actions`

Body: `{"message_id": "9", "action_id": "approve"}` → `{"ok": true}`. `404` unknown message or button,
`410` expired (timed out, one-shot already used, or the server restarted since the message was posted; the
message then gets a `message.edited` with `actions_open: false`).

### `GET /messages?before=<id>&limit=<n>`

History, oldest first: the newest `limit` (1–100, default 50) messages with an id below `before` (omit for
the latest). Returns `{"messages": [<Message>], "last_event_id": N}`; open `/events` with that
`Last-Event-ID` to continue without gaps.

### `POST /upload`

`multipart/form-data` with `file` (required), `text` and `client_msg_id` (optional). The file is saved to the
server's inbox and handled like a Discord attachment (voice memo → transcript, photo → image, PDF → text, the
library may keep it). Returns `{"message": <Message>}`. `404` when uploads are disabled.

### `POST /location`

An OwnTracks JSON message (`_type` `location`, `transition` or `waypoints`, same fields as OwnTracks HTTP
mode) → `[]`. Unknown `_type`s are ignored (`[]`), malformed bodies → `400`, `404` when `location.enabled` is
false. This lets the app replace OwnTracks.

### `GET /files/<id>?exp=…&sig=…`

Download of a file Jarvis sent. No bearer token needed: the URL is signed and valid for 15 minutes; URLs are
minted fresh in every event and history response. `403` bad or expired signature, `404` file gone.

## Sessions

`app.session: separate` (default) gives the app its own conversation (`app:<owner>`). `shared` uses the
Discord main channel's conversation (memory and context continue across both); replies still go to the
channel the message came from. While a turn for the shared conversation is running, a message from the other
channel is batched into that turn and answered there.
