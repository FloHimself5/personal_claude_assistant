# Kiosk page (shared display)

A kiosk is a full-screen browser page served by the Jarvis server at `/kiosk`. The server restricts what the
kiosk token may do (docs/app-api.md "Kiosk"); the page itself holds no secrets and makes no external requests
(strict CSP, same-origin only).

![The kiosk page: clock and orb on the left, tiles for to-dos, weather, shopping, lights, plugs and timer on the right (demo data)](images/kiosk.webp)

**In short:** [pair a browser](#pair-a-kiosk), start it full screen ([commands](#browser-in-kiosk-mode-linux)), done. The rest
is optional: [wake word](#wake-word-hey-jarvis), [another machine](#screen-on-another-machine-than-the-server-kiosk_screen-kioskscreenspy),
[room picture](#room-picture-in-the-lights-panel-optional-kioskroomspy-kioskwebroomjs), [guest Wi-Fi](#guest-wi-fi-qr-optional-off-by-default).

## Pair a kiosk
1. On the server: `uv run assistant kiosk create <name>` prints a one-time code (and QR code). With several
   instances on the machine select one through the environment, not `--instance`:
   `JARVIS_HOME=~/Jarvis/instances/<instance> uv run assistant kiosk create <name>`.
2. Open `https://<your-server>/kiosk` (or `http://127.0.0.1:<dashboard port>/kiosk` on the server itself;
   behind `tailscale serve` use the tailnet URL).
3. Enter the code. The page stores the kiosk token in the browser's localStorage. Revoke with
   `uv run assistant kiosk revoke <name>` (same `JARVIS_HOME` rule); the page then shows "not paired" again.

## The household's own Jarvis (`instances/household.py`, `todos/wall.py`)
A kiosk can run on a person's Jarvis (then its chat, its usage and the to-dos on it are that person's) or on an instance that
belongs to nobody, with the to-dos of everybody who wants them there. What such an instance can and cannot do:
[instances.md](instances.md#household-an-instance-without-a-person). Example: `alex` (admin, the kiosk runs there today), `sam`,
and the new instance `home`. Tell the others first: their due to-dos will hang on the wall.

**Create it** (on the server):
1. `uv run jarvis-instances new home --household --like alex`. This copies the home from `alex`: weather place, stop, light names,
   plugs with their logins, `party:`, `kiosk:` (guest Wi-Fi, brightness, wake word), the chat model, speech settings and the room pictures
   (`data/kiosk_rooms/`). It joins the shares `kitchen` and `home` if they exist, and prints what is left to do.
2. If it says that kitchen or lights are not shared yet, run the line it prints (`jarvis-instances share kitchen alex sam home
   --apply --restart`, the same for `home`). The data moves to the shared folder once, with a backup.
3. Look through `~/Jarvis/instances/home/config.yaml` (short, everything is optional) and `jarvis-instances restart home`.
4. `jarvis-instances share wall alex sam home --apply`. Nobody needs a restart, as long as everybody runs this version.
5. Reach it from other machines: `tailscale serve --bg --https=<port> http://127.0.0.1:<port>` with the port from
   `jarvis-instances list`; `dashboard.public_url` in its config is `https://<your host>:<port>`.

**Move the display over:**
1. A code for the page: `JARVIS_HOME=~/Jarvis/instances/home uv run assistant kiosk create "Wall"`.
2. *Browser on the server's machine:* open `http://127.0.0.1:<port of home>/kiosk` (change the start script) and type the code. The
   page's own settings (tiles, language, wake time) start fresh, because it is a new address. If the wake word listened on the server, set
   `kiosk.wake_word.enabled: false` for `alex` and restart `alex`, or two Jarvis answer.
3. *Screen on another machine:* there, set `server: https://<your host>:<port>` in `~/.config/jarvis-kiosk-screen/config.yaml`, make a
   second code (`kiosk create "Screen agent"`), run `... kiosk_screen pair` with it, then
   `systemctl --user restart jarvis-kiosk-screen`. The page then asks for a code: type the one from step 1. Its settings stay. Wake
   word and brightness belong to the agent and need no change.
4. Check: `... kiosk_screen check`, a lamp, a plug, the shopping list, "what is due today?".
5. Later, on the old instance: `JARVIS_HOME=~/Jarvis/instances/alex uv run assistant kiosk list`, then `kiosk revoke <name>`.

**What is different for whoever talks to it.** Shopping, timers, lamps, light groups ("TV lights"), plugs also by their other names, departures,
the party, brightness and guest Wi-Fi work as on the person's Jarvis. Not the same:
- a light group made at the display is known there only, not in the phones' chats (the ones that existed were copied);
- a trip "to work" or to another place somebody saved in their app is not known: say the address or the stop;
- what it puts on the shopping list says "added by home".
Neither tells the weather, dims the screen or says the Wi-Fi password when asked: these are tiles and buttons.

**The way back:** put the old address into the start script or the agent's `config.yaml`, make new codes on `alex` (`kiosk create`, page and
agent one each), pair again, and switch `alex`'s wake word on again if step 2 switched it off. Then
`jarvis-instances remove home`: the folder goes to `archive/`, it leaves the shares, and everybody's Jarvis deletes what it had
published. Shared kitchen and lights stay as they are.

### The same as commands, in order
On a server that already runs a version with the household instance. `.venv/bin/` and not `uv run`, which could remove installed extras.
`HAND` marks the places where somebody has to stand at the screen; a code is good for 10 minutes.

```bash
# ==== SWITCH: on the server, in the checkout ====
ADMIN=alex; OTHER=sam
.venv/bin/jarvis-instances new home --household --like $ADMIN        # starts it, too
# only if the output says "no shared kitchen yet" / "no shared home yet" (restarts the two others):
#   .venv/bin/jarvis-instances share kitchen $ADMIN $OTHER home --apply --restart
#   .venv/bin/jarvis-instances share home $ADMIN $OTHER home --apply --restart
less ~/Jarvis/instances/home/config.yaml                             # place, stop, plugs, party
.venv/bin/jarvis-instances restart home
.venv/bin/jarvis-instances share wall $ADMIN $OTHER home --apply     # to-dos of both; no restart
.venv/bin/jarvis-instances list                                      # home: HEALTH ok
PORT=$(.venv/bin/jarvis-instances list | awk '$1=="home"{print $2}')
tailscale serve --bg --https=$PORT http://127.0.0.1:$PORT
grep public_url ~/Jarvis/instances/home/config.yaml                  # = SERVER below
JARVIS_HOME=~/Jarvis/instances/home .venv/bin/assistant kiosk create "Screen agent"    # code 1
JARVIS_HOME=~/Jarvis/instances/home .venv/bin/assistant kiosk create "Wall"            # code 2

# ==== SWITCH: on the machine with the screen, in its checkout ====
SERVER=https://<your host>:<port>                                    # from public_url
cd ~/.config/jarvis-kiosk-screen && cp config.yaml config.yaml.before && cp token token.before && cd -
sed -i "s|^server:.*|server: $SERVER|" ~/.config/jarvis-kiosk-screen/config.yaml
.venv/bin/python -m personal_claude_assistant.kiosk_screen pair      # HAND 1: type code 1 (works over ssh)
systemctl --user restart jarvis-kiosk-screen
# HAND 2, at the screen: the page asks for a code: type code 2
.venv/bin/python -m personal_claude_assistant.kiosk_screen check     # "connection ok, paired as a kiosk"
# try: a lamp, "TV lights", a plug, the shopping list, "what is due today?", "party party"
# do not revoke the old pairings yet: the way back needs them

# ==== BACK: on the server ====
ADMIN=alex
JARVIS_HOME=~/Jarvis/instances/$ADMIN .venv/bin/assistant kiosk create "Wall back"     # code 3

# ==== BACK: on the machine with the screen ====
cd ~/.config/jarvis-kiosk-screen && cp config.yaml.before config.yaml && cp token.before token && cd -
systemctl --user restart jarvis-kiosk-screen                         # the agent is paired as before, no code
# HAND, at the screen: type code 3

# ==== BACK: on the server, once the screen works ====
PORT=$(.venv/bin/jarvis-instances list | awk '$1=="home"{print $2}')
tailscale serve --https=$PORT off
.venv/bin/jarvis-instances remove home                               # archived; the to-dos on the wall are deleted
```

Without a screen agent (browser on the server itself): instead of the part for the screen machine, set `kiosk.wake_word.enabled: false` for
`$ADMIN` if it was on and restart it, open `http://127.0.0.1:$PORT/kiosk`, type code 2. Back: the old address, code 3, the wake word on again.

When the new one is settled: `JARVIS_HOME=~/Jarvis/instances/$ADMIN .venv/bin/assistant kiosk list`, then `kiosk revoke "<name>"` for the old
page and agent.

**Everybody's to-dos.** Each person's Jarvis picks what its own kiosk would show (due today or overdue; never private-tagged ones,
bills, notes, or what came from mails and other automations) and writes only that, as short titles with their date, to
`<root>/shared/wall/cache/todos-<instance>.json`. The household's Jarvis reads those files, for current members of the share `wall` only,
and never opens anybody's database.
- **Whose it is:** the first letter in a round badge in the person's colour (`person` and `color` in `instances.yaml`). Same first
  letter: a second one is added (Alex and Alina: `Ae`, `Ai`). Colours too close to each other: the second person gets another.
  Asked, it says "Alex: ...". With one person on the wall there are no badges.
- **Many to-dos:** overdue first, then by date; everybody gets the same share of the lines first; one "3 more" counts the rest.
- **Changes** show within about five seconds, without a working event stream within a minute.
- **A Jarvis that is down:** after 10 minutes its badge is hollow and the panel says "Sam: as of 14:05"; after 6 hours its to-dos are left out.
- **Switch it off for yourself:** `/wall off` in your own chat, or `PUT /household/wall` (docs/app-api.md). The published lines are deleted at
  once. It only concerns this wall: a kiosk paired with your own Jarvis shows your to-dos as before.
- The folder is called `cache` so that backups skip it.

### Find a phone (`findphone/kiosk_*.py`, `kiosk/web/phones.js`, share `ring`)
Somebody at the household's kiosk makes a person's phone ring loudly. Only on the household instance, for members of the share:
`jarvis-instances share ring alex sam home --apply` (no restart). **Each person must also allow it once in the app:** Settings,
Notifications, "Let others ring my phone" (off by default). The kiosk is somebody else, and the phone itself refuses otherwise.

- **By voice or typed:** "find Alex's phone", "ring Sam's phone", "wo ist Sams Handy", "lass Alex' Handy klingeln" need no model call
  (`kiosk_phrases.py`, the whole message must be the phrase and the name one of the household). "Where is my phone" cannot be answered by a
  display that knows nobody: it shows the names to choose from, and for a minute a name alone is an answer. "Stop" or "found it" ends a
  ring. Other wordings go through the model's tool `ring_phone`.
- **By touch:** Settings, "Find a phone", then the person. The dialog says: calling, ringing (with Stop), quiet again, not reachable (with when
  the phone last talked to its Jarvis), cannot be rung from here, or how long to wait.
- **Who decides:** the household's Jarvis only writes a request to `<root>/shared/ring/cache/ask-<household>-<person>.json`. The person's own Jarvis reads
  it (only from a household instance that is a member), rings its phone as `/findphone` does and answers in `answer-<person>.json` with
  the state, never a device name, place or battery level. All instances run as one user of the computer, so the files are a
  division of work, not a wall against somebody with an account there. They are deleted after about two minutes.
- **Switch it off for yourself:** `/kioskring off` in your own chat, or `PUT /household/ring`. The kiosk then says the phone cannot be rung from here.
- **Limits** (`kiosk_ring.py`): one ring at a time, 30 s of rest after each, 6 an hour, kept over a restart. It rings in quiet hours, too.
- **Never later:** a request is good for 20 seconds. A phone that sleeps with an open connection could still get it afterwards; when it
  reports that it rings, its Jarvis stops it at once, so at worst it is heard for a moment.
- **Your phone shows who asked:** a message "Asked for at the kiosk" comes with the ring.

When a phone really rings (from the app's code, `connections/PhoneRing.kt`, `notify/EventStream.kt`):

| Phone | Rings? |
| --- | --- |
| Silent or vibrate | yes: alarm sound at full alarm volume |
| Do Not Disturb | yes where alarms are allowed (Android's default); not in "Total silence" |
| App closed (swiped away) | yes while "Background connection" is on: a foreground service keeps the connection and restarts itself |
| App force-stopped, background connection off | no: not reachable |
| Asleep, battery saver | usually: a foreground service keeps its network; not if the maker's battery management stops the app |
| No network, no Tailscale, switched off | no: not reachable |

After a lost connection the app tries again after 2 s, then ever longer up to 5 minutes; until then the phone is not reachable. To ring
without that connection the app would need a push that wakes it (for example FCM with high priority, or UnifiedPush); there is none. With
several phones all connected ones ring. The app's own Stop button silences the phone at once but does not report it, so the kiosk
counts down until the minute is over; the app could call `POST /devices/ring/stop` then. It could also show `by: "kiosk"` on the ring itself.

## Colour glide in the lights panel (`kiosk/web/glide.js`)
The light mode of docs/fastpath.md ("Colour glide", "Farbverlauf") by touch. In the list of lights every group with colour lamps has a button
beside its name, and the room picture has one for the colour lamps in it. It opens the choices in the panel's place: Off / On first, five palettes
as colour strips, three speeds; "Back" returns. A tap shows on the lamps at once. While it runs the button is amber and names the palette, and
the lights tile says "Glide: Ocean" with the colours at its top.
- It uses `POST /home` `{"action": "glide"}` (docs/app-api.md), which a kiosk could already use for switching; no route was added. It reaches the
  lights and groups of the bridge and nothing else, on a person's instance and on the household's (`tests/test_kiosk_glide.py`).
- Another colour, a scene, "off" or "All off" ends it, as in the app; brightness does not.
- **Misheard words:** the clear phrases need no model. For anything else ("Can't you party?") the kiosk's model has two narrow tools: `party` (start, stop;
  only the plugs and lamps `party:` names) and `colour_glide` (start, stop, palette, speed; only `smarthome.glide.lights`, or the colour lamps
  that are on). `party.phrases`, `media.stt_hotwords` and `smarthome.glide` go along with `new --household --like`; an instance created before needs the
  lines copied by hand.

## Self-healing pairing (optional, off by default)
`kiosk.auto_pair_local: true` lets a kiosk page that runs **on the server's own machine** get a new kiosk token
without a code, e.g. after the instance's data was replaced and the old pairing is gone. The page calls
`POST /api/v1/kiosk/pair/local` (optional body `{"name": "kiosk"}`, 40 characters max) and stores the returned
token like a normal pairing.

The server honours the call only if all of this holds, else it answers `404` (the route is not revealed):
the option is on; the TCP peer is loopback (`127.0.0.1` / `::1`); the `Host` header is exactly `localhost`,
`127.0.0.1` or `[::1]` with the dashboard port; and none of `X-Forwarded-For`, `X-Forwarded-Host`,
`X-Forwarded-Proto`, `Forwarded`, `X-Real-IP`, `Tailscale-User-Login`, `Tailscale-User-Name` is present. A
`tailscale serve` proxy connects from loopback too, but adds those headers and uses the public host name, so
the tailnet URL can never use this route. There is one auto-paired device per name: a re-pair gives that
device a new token and the old one stops working (the table does not grow). Limit 6 per minute overall; every
pairing is written to the admin audit log (device name only, never the token).

Difference to the code pairing: no one-time code is needed, so the only credential is "you are a local
browser". Anything running as a local user on that machine (any process that can reach the loopback port)
can therefore obtain a kiosk token while the option is on. The token has the kiosk scope only (see the route
allow-list in docs/app-api.md). Leave the option off if other people or untrusted programs use that machine.

## What the page does (1280x800 touch)
**Look.** `docs/design-system/` is the source of the colours, type and sizes (`style.css` repeats the values; a test
keeps both equal): quiet surfaces without outlines, one font (Manrope, served from `kiosk/web/manrope.woff2`, SIL Open
Font License beside it; nothing is downloaded), line icons, blue only for Jarvis (orb, Talk, focus, running timer),
amber for "on" and "needs you". After sunset `body.night` switches to the darker night values.

**Layout.** Left: the clock and date (the only clock), the **stage** with the orb, the "I heard" block, Jarvis's line and
the Talk button (+ keyboard). A long answer scrolls, its last line fades while there is more. A status pill appears under
the date only when something is wrong. Right: speaker, DE/EN, brightness (when available) and settings above a grid of
**tiles** that show live data at a glance:

| tile | shows | feed (same as its panel) |
|---|---|---|
| Today | the next departure with its delay and the one after (only with "Show departures" on, hidden lines left out) beside the to-dos (overdue first, amber); without departures only the to-dos. No weather, no calendar | `GET /kiosk/glance`, `GET /todos` |
| Weather | a line icon for the sky, today's high, the low, the sky in words and the rain chance. Hidden without weather. The panel adds the next 8 hours and the coming days | `GET /kiosk/glance` |
| Shopping | count of open items and as many of them as fit | `GET /kitchen/shopping` |
| Lights | how many rooms / plug-lights are on, and which | `GET /home`, `GET /plugs` |
| Plugs | total power, how many are on of all | `GET /plugs` |
| Timer | the running countdown with a ring; amber when done | client side |

**The size belongs to the place** (`tileSizes` in tiles.js): the first tile is wide, the next two half, the last three
small, and no number of visible tiles leaves a hole. A tile shows what fits its size. Text never breaks inside a word: a
line that is too long loses whole words, a list that is too long ends with "3 more".

Tiles refresh every 30 s while home is on screen (not on the idle clock), at once after every reply (see "Tiles" below), and the panels fill the same cache, so
opening one updates its tile. A feed that is refused or missing hides its tile quietly (quiet calls: a `403`
never unpairs). **Tap a tile and it grows into its panel in place** (the panel covers the tiles and the buttons above
them, so the orb and Talk stay usable); the close button (or the same tile) shrinks it back. The page fits 1280x800,
stays usable at 1024x640 (smaller type), has its own layout on a small screen (next section) and grows on large screens (from 1700x950); the orb is fitted to the
room left on the stage. With the on-screen keyboard open the lower tiles are covered, not squashed.

**Motion** (calm, transform/opacity only; `prefers-reduced-motion` turns all of it off): press = the button sinks
6 % and darkens while held; shopping check-off = a line draws through and the row dims and stays; light presets =
a highlight slides to the new level and the bulb dot brightens; timer done = the ring turns amber and two waves
spread out (with the banner and chime); panels grow from / shrink into their tile; wake = the idle clock flies to
the header clock while home fades in (the waking touch never reaches a button). The orb's state changes are the
app's own colour morph (orb.js, unchanged). `setNight(true)` in app.js sets `body.night`, which calms it further
(panels only fade, the waves run twice, the clock fades instead of flying); `idle.js` turns it on at night (see
"Idle screen" below).

**Try it on a laptop** (fictional demo instance, no real data): `scripts/screenshots/run_kiosk_demo.sh` opens a
1280x800 app window (the first run seeds the demo; later `--no-seed`), and
`scripts/screenshots/run_kiosk_demo.sh --no-seed --headless-shot out.png` takes a screenshot of the home screen.

- **Orb** (see "Orb" below): idle, listening with the live mic level, thinking,
  speaking, plus offline while the server is unreachable and needs-you while a timer rings. Under
  `prefers-reduced-motion` it snaps to the pose and stands still, like the app (the state label stays).
- **Talk** is hold-to-talk, exactly like the app's orb (Pointer Events, mouse and touch): hold the orb or the
  Talk button, recording starts at once and the label reads `RECORDING m:ss · slide away to cancel`; release sends
  (`SENDING…` until the reply starts); slide more than 120 px away and the orb shows the cancel look
  (`Release to cancel`), releasing there discards; a press shorter than 0.6 s sends nothing and shows `Hold the orb
  to talk`; a second finger is ignored; a cancelled gesture, the page going to the background or a lost connection
  discards; at 30 s the recording is sent automatically. No tap toggle, no Cancel button. The recording (MediaRecorder, webm/ogg/mp4 as the browser offers) goes to `POST /upload` with
  `lang`. Your words and the reply show as text; the spoken `audio` of the reply (arrives as `message.edited`)
  plays when the speaker toggle (top right, always visible, remembered) is on. If the browser refuses autoplay
  a one-time "Tap to enable sound" bar appears. A blocked or missing microphone gives a clear message; **Type**
  opens a small text box and the on-screen keyboard (see below). No person chips (anonymous guest).
- **Tiles** open their panel: Shopping (add, done, remove, clear ticked), Lights (every room and "All lights" get a
  row of big buttons Off / 25% / 50% / 75% / 100% (`LIGHT_PRESETS` in app.js; the nearest one is highlighted, the row
  updates at once and is reconciled with `GET /home` every 30 s while open; rooms without brightness get Off / On;
  up to 6 Hue scenes as buttons, active first, via `POST /home {action: scene}`; `/home`), plugs flagged `light: true` in `GET /plugs` are listed below the rooms with Off / On (`POST /plugs/{name}`
  `{"on": bool}`, state refreshed every 30 s; the block hides if `/plugs` is refused or empty); on the "All lights" row
  Off and 100 % also switch every plug-light off / on (25/50/75 leave them alone; critical plugs are never switched
  off in bulk), Plugs (on/off; a critical plug needs a second tap to switch off), Timer (1/5/10/15 min or custom,
  client-side only, kept in localStorage across reloads, chime and orb pulse when done), Today (the
  to-dos, up to 7, and the slipped ones) and Weather (the tile's big version, every glance field, the next hours; `GET /kiosk/glance`, refreshed every 5 min).
- **Idle:** after 2 minutes without touch the page shows a dim clock with date, weather line, the next 3
  departures (`GET /kiosk/glance`, every 5 min) and the to-do count (both only with "Idle screen: departures and
  to-dos" on in Settings); any touch wakes it (so does a timer ring or an incoming reply). Missing data
  (no weather or stop, todos refused or empty) hides its block; a failed fetch keeps the last data. Departures on the idle
  clock obey the Settings "Departures" section below. The block shifts a few pixels every 5 minutes and drifts slowly
  against burn-in; behind it runs the idle scene (the sky
  outside, see "Idle screen" below); at night only the clock, the date and the one line show. The Today panel shows the same with weather min/max/rain, up to 6
  departures with delay and up to 10 todos.
- **DE/EN** switch on screen (also on the pairing screen), remembered, sent as `lang` on chat and upload.
- **Offline and self-healing:** the event stream reconnects with exponential backoff (1 s doubling to 30 s,
  jitter) and drops a stalled stream (no bytes for 90 s; the server pings every 15 s); status is polled every
  15 s (4 s while down). A slim "Reconnecting..." banner appears after 8 s of failure and goes on success; then the
  open panel, glance and todos are re-fetched. On `401`/`403` from a core call (or with no token) on
  `localhost` / `127.0.0.1` / `[::1]` the page calls `POST /kiosk/pair/local` (`{"name"}` from localStorage
  `jarvis.kiosk.name`, default `kiosk`), stores the new token and shows "Reconnected"; at most one try per 30 s.
  If that answers `404` (option off) or the page is not on loopback, the code pairing screen appears. The token
  lives only in localStorage and is never shown or logged. Optional feeds (`/plugs`, `/todos`) use a quiet
  call: their `403` never unpairs.
- **Auto-update:** every 10 minutes and after each reconnect the page fetches every served page file (`PAGE_FILES`: every file in `ASSETS`, e.g. app.js, orb.js, tiles.js, style.css, index.html; `no-store`) and
  compares a length+hash with the loaded one; if it differs, or the server was unreachable for more than 3 minutes,
  it calls `location.reload()` once the idle clock is showing and nothing is recording, speaking, ringing or
  waiting for a reply. `reload` keeps the single history entry, so Exit (`window.close()`) still works.
- Only routes on the server allow-list are used; nothing else is reachable.

## Small screens (800x480, e.g. the 7 inch Raspberry Pi display)
A window at most 860 px wide or 620 px high gets the small layout by itself (the last media blocks of `style.css`; there is
no setting). It also covers 1024x600, 800x600 and 720x1280 (upright: orb above, tiles below). Fewer words, not smaller ones:
- **Large from across the room:** clock 68 px, next departure 50 px, a running timer 38 px, Jarvis's line 24 px. Nothing is
  below 16 px; touch targets are at least 48 px (9 mm on that display), 8 px apart.
- **All six tiles stay.** The three small ones show one figure ("2 on", "145 W", "Set one") without the line below it, the
  timer has no ring, Weather leaves out the rain chance on a low screen. The panels have the rest.
- **Panels:** the shopping input stands beside the close button and stays in view while the list scrolls; Remove is a cross;
  Lights and Plugs in the room's header are icons (their names stay as labels); the room's switches are three in a row;
  Weather does not repeat high and low.
- **Keyboard:** 236 px high, without the echo line, because the input itself stays visible (with two to three shopping
  items). The message to Jarvis lies over the keyboard in full width and goes away with it.
- The orb takes the room his line leaves, from 84 px up, and its canvas has exactly that size. While he has a line on screen
  the state label under the orb is left out.

`tests/test_kiosk_small.py` checks these rules, and that no small-screen rule applies at 1280x720 and above.

## Room picture in the lights panel (optional, `kiosk/rooms.py`, `kiosk/web/room.js`)
With a room folder the Lights tile opens a picture of the room whose lamps can be tapped; the panel's header switches
between the room(s), the list of lights and the list of plugs. Without one the panel shows the lists as before. The
folder is private data of the instance, never part of the repo, and is read on every request (no restart):

```
<data_dir>/kiosk_rooms/<room>/room.json      <room> = a-z 0-9 - _ ; several rooms are sorted by this name
<data_dir>/kiosk_rooms/<room>/*.webp         also .png .jpg, at most 6 MB each
```
```json
{"name": "Garden shed", "width": 1500, "height": 1240,
 "dusk": "dusk.webp", "day": "day.webp",
 "always": [{"image": "lantern.webp", "day_opacity": 0.25}],
 "lamps": [{"light": "Workbench", "image": "bench.webp"},
           {"plug": "Heater", "name": "Heat lamp", "image": "heat.webp", "day_opacity": 0.45}]}
```
- All pictures have the same size and view. `dusk` (needed) and `day` show the room without any lamp. Each lamp picture
  holds only that lamp's light, transparent elsewhere; the page adds the ones that are on (`plus-lighter`), so any mix
  works. In a 3D program: render the room once per lamp with every other light off, on black, and turn black into
  transparency. `always` = lights without a switch. `day_opacity` = how strong a layer is by day.
- `light` = a Hue room, zone, alias or single lamp, `plug` = a plug, each by its name in Jarvis (upper/lower case does not
  matter). `name` is the label; without it the device's name is used.
- `standby_w` (plugs only): a TV whose plug is on but which draws less than this many watts counts as off. Switching it on
  cuts its plug for 3 seconds, so only use it for a device that starts by itself when power returns. A critical plug is
  never cut this way.
- The switches use the ordinary `POST /home` and `POST /plugs/{name}` with the kiosk's rights. They show what the devices
  report, refreshed every 10 s while open and after each tap, so a lamp switched elsewhere changes here too; an unreachable
  or unknown device is dark, dashed and cannot be tapped. A critical plug asks for a second tap, "All off" leaves it alone.
- The state from an earlier visit is not shown: until the devices answer, the switches rest and "All off / All on" is hidden.
- With the look "Always dark" (default) the dusk picture shows all day; else day or dusk follows the glance's sun, without
  a location 7:00 to 19:00.
- The app's Home section shows the same room (`GET /home/rooms`, docs/app-api.md); there a tap on the glowing thing in
  the picture switches it too.
- Routes: `GET /kiosk/rooms` and `GET /kiosk/rooms/{room}/{picture}`, for kiosk devices only (`403` for others). Only
  pictures a valid manifest lists are served; paths, links and other files answer `404`. A broken room is skipped with one
  log line. The page fetches the pictures with its token and shows them as `blob:` images.

## Orb
Two drawings, one interface. **`kiosk/web/orbgl.js`** (WebGL, one shader) is the one normally seen: a sphere with slowly
moving light inside, rings with real depth, dots that light the sphere as they pass and leave a trail; same state names,
hues, rings and dots as the app's orb. It draws 30 frames a second at rest and none while the page is hidden, the idle
scene shows (`setPaused`) or reduced motion is on. It watches its own frame time: below about 38 frames a second it lowers its
resolution (100, 75, 50 %), and if that does not help, or WebGL is missing or lost, **`kiosk/web/orb.js`** takes over for
good (until the next reload). `/kiosk?orb=2d` forces the fallback. The rest of this section is about orb.js.

`kiosk/web/orb.js` is a 1:1 port of the app's orb: `ui/OrbLogic.kt` (states, hues, beat, simulated speech
level), `ui/OrbMorph.kt` (OKLab colours, per-state pose, the critically damped springs with 8 ms sub-steps,
breathing/moon/spin clocks, level follower 60 ms attack / 250 ms release) and `ui/Orb.kt` (`OrbPainter`,
`drawOrb`, `orbits`: same gradient stops, radii, the `unit()` rule with S150, dashes, trails, `FROZEN_LEVEL`
under reduced motion). Same constants; the parameters live in `Float32Array`s. **A change in any `Orb*.kt`
must be mirrored in `orb.js`** (`ui/OrbShader.kt`, `OrbLogic.inner` and `OrbLogic.flow` are the twins of `orbgl.js`), and the app's `OrbMorphTest`/`OrbLogicTest` are ported in
`tests/js/orb_test.js` (run by `tests/test_kiosk_orb.py` when `node` is installed).

API: `JarvisOrb.create(canvas, {diameter, dark: true, hue: 197, reducedMotion})` returns
`{setState(name), setLevel(0..1), setAgents(n), setReducedMotion(bool), setDiameter(px), destroy()}`. Names are
the app's states, lowercase: `idle listening recording cancel thinking speaking tools needs_you offline`.
`setLevel` takes the raw mic level; the morph smooths it like the app. Speaking uses the app's simulated level.
The loop runs on `requestAnimationFrame` (dt from its timestamps, the first frame after a start is dt 0 like
`withFrameNanos`), stops while `document.hidden` and after `destroy()`, and draws in device pixels
(`devicePixelRatio` plays the role of the app's density).

Kiosk state -> app state (`JarvisOrb.KIOSK_STATES`):

| kiosk | app | why |
|---|---|---|
| idle | `idle` | |
| listening (held orb recording, mic level) | `recording` | the kiosk records like the app's push-to-talk |
| thinking (upload or reply pending) | `thinking` | |
| speaking (reply audio playing) | `speaking` | |
| cancel (finger slid away while holding) | `cancel` | releasing discards |
| alert (timer ringing) | `needs_you` | |
| error / offline (server unreachable) | `offline` | |

The accent is Blue (197, the app's default, the Fjord teal); like every served page file, `orb.js` is part of the
auto-update check (`PAGE_FILES` in app.js).

## What Jarvis heard
Directly under the orb an "I heard" block (DE "Ich habe verstanden") shows the transcript in quotes in large
type (3 lines, then an ellipsis), as soon as the transcript arrives, and **fades 5 seconds later** (`HEARD_SHOW_MS` in app.js, restarted only by a new message; the
latest request is the only one shown). Between release and transcript it says "Transcribing..." with a pulse
(reduced motion: no pulse). An empty transcript or one without letters/digits shows "I could not understand
that, please try again" and resets the orb (nothing stays "working"); a failed upload shows "Could not send,
please try again". The reply stays below, set apart by an accent bar. On page load only the last reply is restored from `GET /messages?limit=10` (an old "I heard" is not shown again). There is no History tile or panel.

## Open it on the Steam Deck
Desktop Mode, Chromium or Firefox in kiosk mode (commands below), pointing at the server's `/kiosk` URL. Pair
once; after that the Deck can boot straight into it (autostart entry running the same command). **Settings:** the gear button (top right of the home screen; on the idle clock a tap wakes it, then tap the gear) opens a full-height Settings panel: language, sound, dim-to-clock delay (1/2/5/10 min), full screen on/off, `Forget this kiosk` (two taps, back to pairing), server status, and at the very bottom a big `Exit kiosk` button (asks `Leave`/`Stay`, leaves full screen, calls `window.close()`; if the window stays open it shows how to close it with Alt+F4). **To leave without the panel:** hold the clock on the idle screen, or the small dot in the
bottom-right corner of the home screen, for 3 s (a ring fills), then tap `Leave` (`Stay` or 10 s cancels). The page
calls `window.close()`, which Chromium allows for an `--app`/`--kiosk` window; the page never navigates, so the
history has one entry. If the window stays open the page says so: press `Alt+F4` or ask the admin. Test the microphone permission once with a normal window first.

## Screen on another machine than the server (`kiosk_screen/`, `kiosk/screens.py`)
When the server runs elsewhere (e.g. on a Raspberry Pi), the machine with the screen runs the **kiosk screen agent**
instead of a server: one process as a systemd user service, from the same checkout. It listens for the wake word, sets the
brightness and serves the page of the remote server at `http://localhost:8787/kiosk`, so the browser start, the page's
pairing and its settings stay as they were. The one-machine setup does not use any of this.

**Install on the screen machine** (no root; the server must already run a version with screen agents):
1. Stop the server that ran here, it holds the port: `systemctl --user disable --now <its unit>`.
2. In the checkout: `git pull`, then `uv sync --extra wake`.
3. `.venv/bin/python -m personal_claude_assistant.kiosk_screen install --server https://jarvis.example.net`
   writes `~/.config/jarvis-kiosk-screen/config.yaml`, the service `jarvis-kiosk-screen.service` and a browser autostart entry
   (`--no-browser` leaves that out, e.g. when an own start script already opens `http://localhost:8787/kiosk`).
4. `... kiosk_screen wake-setup` downloads the wake word model (once; not needed if it was used here before).
5. On the server: `uv run assistant kiosk create "Screen agent"`. Here: `... kiosk_screen pair` asks for that code.
6. `systemctl --user daemon-reload && systemctl --user enable --now jarvis-kiosk-screen.service`
7. `... kiosk_screen check` shows what works. `... kiosk_screen browser` opens the page now; later the autostart does.
   If the page asks for a code (the server's data was not taken along), create a second one: page and agent are two devices.

Log: `journalctl --user -u jarvis-kiosk-screen`. After an update of the checkout: `systemctl --user restart jarvis-kiosk-screen`.

`config.yaml` (only `server` is needed):
```yaml
server: https://jarvis.example.net
allow_http: false        # true accepts plain http: token and voice travel unencrypted, only inside a VPN
port: 8787               # loopback port of the page
display_control: true    # brightness of this machine (KDE)
wifi_qr: false           # true: the guest QR shows the Wi-Fi of THIS machine; use a guest network
wake_word: {enabled: true, threshold: 0.5}     # same keys as kiosk.wake_word, see "Wake word"
browser: [flatpak, run, org.chromium.Chromium, "--app={url}", --start-fullscreen]
```

**What was local, and where it is now:**

| assumption (one machine) | with the agent |
|---|---|
| wake word: the server reads its own microphone (`kiosk/wake.py`, `kiosk/feature.py`) | the agent listens; the server passes `kiosk.wake` to the page on that screen only. Leave `kiosk.wake_word` off on the server |
| brightness: the server calls `gdbus` (`kiosk/display.py`, `GET/POST /kiosk/display`) | the server asks the agent, which runs the same command. There is no on/off, only 1 to 100 % |
| `kiosk.auto_pair_local`: browser and server on loopback (`app_api/kiosk_local.py`) | not available, on purpose; the proxy refuses the route too. A lost pairing needs a new code |
| guest QR with `source: current` reads the server's network (`kiosk/wifi.py`) | `wifi_qr: true` answers on the screen machine, the password does not go to the server; else the server's answer |
| microphone in the browser needs https or localhost (`app.js`, `idle.js`) | the page is on `localhost` |
| the browser start waits for localhost | the agent answers at once, with a clock and "cannot be reached" until the server is there |
| sound: replies, chimes and timers are played by the page (`app.js`), made by the server | unchanged |
| day/night compares the server's time with the page's clock (`glance.py`, `idle.js`) | both machines need the same time zone and network time |
| battery warnings read the server's battery (`power/`) | they no longer cover the screen machine |

**How it works.** The agent holds its own `/events` stream and reconnects by itself (up to 30 s apart). The browser talks
to the agent's loopback proxy, which passes only `/kiosk` and `/api/v1/` on and adds a random `X-Jarvis-Screen` id; that
links page and agent on the server. A wake word heard while the server is away is dropped.

**Rights.** The agent is a kiosk device (created by `assistant kiosk create`, revoked by `kiosk revoke`); it refuses to keep a
token with more rights. The token lies in `~/.config/jarvis-kiosk-screen/token` (0600), is never logged, and the proxy never
lends it to a caller. The proxy listens on `127.0.0.1` and answers only pages from there. Before the wake word no audio leaves
the machine; the agent only ever sends the score and the time.

## Screen brightness (optional, Linux + KDE Plasma)
Off by default. Enable in `config.yaml`: `kiosk: {display_control: true}` and restart. The home header and the
idle clock then show a sun button; it opens "Screen brightness" with 10 / 25 / 50 / 75 / 100 % (closes after
10 s). The chosen level is remembered in the browser and re-applied once when the page loads (the level resets
at boot). How: the server (a systemd user service on the same machine) calls `gdbus` on the session bus,
`org.kde.Solid.PowerManagement` `BrightnessControl` (`brightness`, `brightnessMax`, `setBrightness`); the bus
address defaults to `unix:path=$XDG_RUNTIME_DIR/bus`. No root. Routes: `GET/POST /api/v1/kiosk/display`
(kiosk allow-list). 0 % is never allowed (minimum 1 %): a black screen on a touch-only kiosk cannot be undone
by touch. If the call fails (not Linux, no `gdbus`, no PowerDevil) the button stays hidden.

## Idle screen (`kiosk/web/idle.js`, `scene.js`, `idle.css`)
- **Look** (Settings): "Always dark" (default) keeps the dark page, the night sky and the dusk room picture all day, while
  the screen brightness and the weather line still follow the sun. "By the sun" and "Day" bring back the day look.
- **Day / night** by the sun: `glance.sun` (`sunrise`/`sunset` as times of day, else `is_day`), re-checked every
  minute; without a home location or on polar day / night (`sun: null`) a fixed 07:00-20:00 is day. The times are
  the server's local clock, compared with the kiosk's clock (same machine on the Deck). Settings `Day / night` can
  force Day or Night.
- **The sky outside** (`scene.js`, a 2D canvas behind the clock block; Settings `Idle screen` = Auto): a window towards the
  noon sun, from the horizon to the zenith, painted by one painter for the whole day, so day and night flow into each
  other. The **light** follows the real sun height (from the rounded home location; without one, a curve through sunrise and
  sunset). The **weather** comes from the glance: today's sky (`clear partly cloud fog rain storm snow`), corrected by this
  hour's rain chance (below 30 % a rainy day shows clouds only, from 65 % a dry one shows rain). By day: sun, clouds, rain,
  snow, fog. By **night**: the brightest stars and their constellations (`skydata.js`), a faint star field with the Milky Way in
  its real place, the moon with its phase, thinner behind clouds, and a shooting star about every four minutes. Settings
  `Night sky` switches the constellation lines (`With constellations` / `Stars only`) and the star names. The other choices
  stay: Ember (the former fireplace glow), Stars (night all day) and Clock only.
- **Cost:** gradient, stars and clouds are painted into off-screen canvases once a minute (5-35 ms, 0.1-0.4 s the first time,
  prepared 4 s after loading); a frame copies them and adds the twinkling stars or the drops: 0.2-0.7 ms with a graphics chip,
  6-10 ms without (Apple M1, 1280x800). About 10 frames a second, 24 with rain or snow, 30 for the second of a shooting star;
  it sleeps in between, and draws nothing while the page is hidden or awake. With reduced motion one still frame a minute.
- **Burn-in:** the sky and the clock block drift, clouds pass, sun and moon wander, and the block moves down or up while the
  sun or moon would stand in the digits.
- **One line** under the date, at most, and only from data the kiosk may read (`pickLine`, first match): a running timer; a
  train within 45 minutes that is cancelled or at least 3 minutes late (not with the departures list switched on); from 23:00
  to 5:00 lamps that are still on (looked up every 10 minutes then); rain or snow that begins within 5 hours; from 18:00 rain,
  snow or frost tomorrow when today had none. Otherwise the weather by day and nothing by night.
- **Night mode** (Settings switch, default on): `body.night` at night, so the whole UI calms down (the night CSS
  rules); with the display control (`GET /kiosk/display` -> `available`) it also sets `Night screen brightness`
  (10/25/50 %, default 25) and `Day screen brightness` (50/70/100 %, default 100) on page load and at each
  day / night change. A level picked with the sun button stays until the next change. The brightness rows hide
  when there is no display control (e.g. a laptop). Everything is kept in localStorage (`jarvis.kiosk.idle.*`).
- **Wake on voice** (Settings switch, default **off**; the first switch-on asks for the microphone): while the idle
  screen shows, the mic is opened with an analyser only (levels, no recorder; a tiny dim dot bottom left shows it).
  An adaptive noise floor learns the room; a voice level above it for ~400 ms wakes the screen (clock to corner) and
  starts a recording through the normal hold-to-talk path, ended by 1.2 s of silence or after 10 s. No speech within
  5 s: cancelled, nothing is sent. At most one wake per 20 s and 10 per hour. The mic closes when the idle screen
  goes, when switched off or when the page is hidden. Chromium may keep audio suspended until the page has been
  touched once since loading (kiosk start flag `--autoplay-policy=no-user-gesture-required` avoids that).
- Pure logic (day/night, brightness plan, wake detector, end-of-speech watch) is tested under node:
  `tests/js/idle_test.js` via `tests/test_kiosk_idle.py`.

## Wake word (Hey Jarvis)
A small listener inside the Jarvis server hears the phrase "Hey Jarvis" and tells the kiosk page (event
`kiosk.wake`, docs/app-api.md) so it can wake and listen. It uses the open-source openWakeWord detector with its
pretrained `hey_jarvis` model, so it only reacts to the phrase (better than a loudness trigger). Linux only, and
the server must run on the same machine as the kiosk; otherwise the screen agent listens ("Screen on another machine").

Setup on the Deck:
1. `uv sync --extra voice --extra wake` (installs openwakeword on onnxruntime; the tflite runtime is not needed).
   Name every extra the server uses: `uv sync` removes the others ([updating.md](updating.md)).
2. `uv run assistant kiosk wake-setup` (downloads the small pretrained models, a few MB; also done on the first start when online).
3. In `config.yaml`: `kiosk.wake_word.enabled: true` (see `config.example.yaml`), then restart the server.

If it stays off, the server log has one line saying why (not Linux, no `pw-record`, extra missing, model missing
and offline). `/doctor` also notes a missing capture command or extra.

Privacy: the microphone is read on the machine the server runs on, frame by frame (80 ms) in memory. Audio never
leaves the machine, nothing is recorded, stored or logged; only a detection and its score are logged. PipeWire
lets the browser use the microphone at the same time, so the page's own listening keeps working.

Tuning: `threshold` (0.1-0.99, default 0.5): raise it for fewer false wakes, lower it if "Hey Jarvis" is missed.
`min_consecutive` (default 1, 80 ms frames) needs the score above the threshold that many frames in a row.
`cooldown_seconds` (default 8) is the quiet time after a detection. `command` is the capture argv (no shell); it
must write raw 16 kHz mono s16le to stdout. Without PipeWire use `[parec, --rate=16000, --channels=1, --format=s16le]`.
`model` may be a path to a custom `.onnx` model. A capture failure restarts it with a growing pause (2 s up to 60 s).

Licence: openWakeWord's pretrained models are CC BY-NC-SA 4.0 (non-commercial): fine for a household. For a
public release, train a custom word instead (openWakeWord can train from synthetic speech) and point `model` to it.

## Guest Wi-Fi QR (optional, off by default)
Recommended: `config.yaml`: `kiosk: {guest_wifi: {source: current}}`. The QR then always describes the Wi-Fi the
host is connected to **right now**, read live from NetworkManager (`nmcli`, fixed argv, no shell, 5 s timeouts),
so it follows the network automatically; no ssid or password in the config. Needs Linux with NetworkManager and
the server running in the user's own session (a systemd user service): only there `nmcli -s` may read the
password without root. Result is cached for 20 s. `404` when there is no active Wi-Fi (Ethernet only), the
network is WEP, or the password is unreadable (for example from a plain SSH session).

Alternative, a fixed network (`source: config`, the default): `kiosk: {guest_wifi: {ssid: GuestNet, password: correct-horse-battery, security: WPA, hidden: false}}`
(see `config.example.yaml`; `security` is `WPA` (password 8-63 chars), `WEP` or `nopass` (empty password); ssid 1-32
chars). Use a **guest network only**: the kiosk is a shared display, so anybody at it can read the password.
`GET /api/v1/kiosk/wifi` (kiosk allow-list, owner tokens too) returns `{ssid, password, security, hidden, payload,
qr_svg}`: `payload` is the standard `WIFI:T:...;S:...;P:...;;` string (backslash before `\ ; , : "`), `qr_svg`
an inline SVG (attributes only, no script/style/links, white background with quiet zone) that scans on a dark
page. `404` when the section is absent; responses are `no-store` and never logged. The password is masked in
the diagnostics bundle (`<set>`). The page shows it from Settings, see "Tiles" below.

## Browser in kiosk mode (Linux)
- Recommended (Steam Deck, Flatpak): `flatpak run org.chromium.Chromium --app=http://localhost:8787/kiosk --start-fullscreen`
- Chromium: `chromium --kiosk --noerrdialogs --disable-infobars --autoplay-policy=no-user-gesture-required --user-data-dir=$HOME/.kiosk-profile https://<server>/kiosk`
- Firefox: `firefox --kiosk --private-window https://<server>/kiosk` (a private window forgets the token; use a
  normal profile to stay paired).
- Microphone: allow it once for the page origin; plain `http://` works only on loopback.

## On-screen keyboard (`kiosk/web/keyboard.js`)

The kiosk window is full screen, so a system keyboard (Steam's) would open behind it. The page has its own touch
keyboard, docked at the bottom (40 % of the height, 48 % below 1100x700, 236 px on a small screen; keys >= 56 px at
1280x800, >= 44 px at 1024x640, >= 48 px on a small screen), full width, in the Fjord tokens, with an echo line on top that mirrors the text and caret (not on a small screen).
- **Opens** when Type is pressed or a text input/textarea gets focus from a pointer (touch or mouse; not Tab, not
  code; never for buttons, sliders or checkboxes). **Closes** on the chevron key, on Enter (the form is submitted
  with `requestSubmit`, so the page's own handlers run), on a tap outside the keyboard and inputs (the form's own button, e.g. Send or
  Pair, closes it with its click, so the button does not move away under the finger), when the panel of
  the focused input closes, and when the page goes idle. The board shrinks to make room; the orb gets small or hides.
- **Layers:** DE QWERTZ (with the umlauts and sharp s) or EN QWERTY, following the page language (also when switched
  while open); `123` / `ABC` toggles numbers and the symbols `. , ! ? @ - _ / : ; ( ) ' " & + =` and the euro sign;
  a numeric pad for `type=number` / `inputmode=numeric` (timer minutes). Shift: tap = one capital, quick double tap =
  caps lock (accent fill); an empty field starts with a capital. Backspace and the arrows repeat while held. The
  Enter label comes from the input's `data-kb` (`send`, `add`, `start`, `pair`), else OK (textarea: newline).
- **Mechanics:** keys act on `pointerdown` with `preventDefault`, so the real input keeps focus and caret; text goes in
  via `value` + `setSelectionRange` and a bubbling `input` event; selections and the caret are honoured (number inputs
  have no caret: typing appends). A physical keyboard keeps working. Slide-up and key press use only transform and
  opacity; reduced motion drops them. Strings: the `kb*` keys of the app.js table (DE/EN).
- **New text field in a panel?** Give it `data-kb="add|start|send"` for the Enter label; nothing else is needed.
- Tests: `tests/js/keyboard_test.js` (pure logic under node) and `tests/test_kiosk_keyboard.py` (static contract); real taps in
  Chromium: `uv run --with playwright pytest -q tests/test_kiosk_keyboard_tap.py` (skipped without Playwright).

## Settings: departures, and the glance's hourly weather
- **Departures** section in Settings: the switch "Show departures" (default on; controls the Today tile and the idle clock, key `jarvis.kiosk.deps`) and a toggle per line (`jarvis.kiosk.lines` = every line ever seen at the stop, it grows; `jarvis.kiosk.lines.hidden` = switched off). A hidden line disappears everywhere departures appear; "Reset" shows all again. The glance returns up to 12 departures so a filter still leaves enough.
- The glance has an additive `hourly: [{time, temp, rain_pct}]` (next 8 hours from the current hour, from the briefing's hourly forecast; `null` when unavailable); the Weather panel shows it as hour columns.

## Tiles: rearrange, weather days, guest Wi-Fi, instant refresh (`kiosk/web/tiles.js`)
- **Rearrange:** hold a tile for 0.6 s without moving (less than 10 px) and edit mode starts: the tiles wiggle
  gently (an outline instead under reduced motion and at night), the held tile lifts and follows the finger or
  mouse (Pointer Events, captured by the grid; a second finger is ignored), the others glide out of the way (FLIP,
  transform only), release drops it. In edit mode a tile can be dragged at once, and a tap on a tile does not open
  its panel. `Done` (header pill), a tap outside the grid, 60 s without a touch, the idle screen, a panel or the
  keyboard end it. A normal short tap opens the panel as before. The order is saved as a JSON array of tile ids
  (`data-panel`) in localStorage `jarvis.kiosk.tiles.order` and restored at load: unknown ids are ignored, new
  tiles go to the end, a tile hidden for missing data keeps its place in the order but is skipped while dragging;
  a tile takes over the size of the place it is dropped on. Settings `Reset tile
  layout` restores the page order.
- **Weather days:** the glance's `weather.days` (`[{date, min, max, rain_pct, sky, summary, hourly}]`, up to 7,
  index 0 = today) turns the Weather panel into a pager: swipe left for the next day, right for the previous one
  (more than 60 px, mostly horizontal; the day follows the finger), the big arrow buttons or the keyboard arrows.
  Never before today: a pull to the right at today springs back with a small overshoot. Label `Today` /
  `Tomorrow` / weekday and date (DE/EN), dots for the position. Today shows the glance's own fields and next hours,
  later days their own min/max/rain/sky and up to 8 hour columns spread over the day. The tile keeps showing
  today; closing the panel resets to today. Without `days` (or with one) the panel shows today only, no arrows.
- **Guest Wi-Fi:** Settings shows a `Guest Wi-Fi` row (`Show QR`) only when `GET /kiosk/wifi` (quiet) answers
  `200`. The overlay fetches fresh on every open (`no-store`). The `qr_svg` is parsed with `DOMParser`
  (`image/svg+xml`), checked against a whitelist (only `svg`/`rect`/`path`; attributes `viewBox width height x y
  d fill shape-rendering transform xmlns role aria-label` with strict value patterns; no text, comments,
  scripts, links, styles or handlers) and rebuilt node by node; anything else shows an error. The server markup is
  never inserted as HTML. `Show password` reveals it for 20 s; the overlay closes after 60 s, with Settings and
  when the idle screen starts; the password lives only in memory while the overlay is open (never logged, never in
  localStorage).
- **Instant refresh:** an assistant reply that is not the voice echo (a chat or voice command, tool turns
  included) re-fetches the tile feeds (`/home`, `/plugs`, `/kitchen/shopping`, glance, `/todos`) and the open panel
  (without the "Loading" flash; not while you type in it) at once, and again 2.5 s after the last reply (devices
  report late). Replies in a burst fold into one extra refresh at most 0.8 s later. The 30 s refresh stays.
- Pure logic (order merge/move, press and swipe classification, day stepping, the SVG whitelist, the refresh
  planner) is tested under node: `tests/js/tiles_test.js` via `tests/test_kiosk_tiles.py` (which feeds it the
  server's real QR SVG). `tiles.js` is a new served file: a running server needs a restart to serve it.

## Developing the page
The font is a file of its own and not part of the update check. Files in `kiosk/web/` are served from the `ASSETS` table, which is read once at server start: edits to existing files show on reload, but a NEW file there needs a server restart (and an entry in `ASSETS`).
