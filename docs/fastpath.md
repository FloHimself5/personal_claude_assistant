# Fast path (local commands)

Simple, unambiguous commands are answered instantly and locally, without a Claude run, even while Claude is
busy with another turn or offline. The idea comes from Home Assistant Assist's local sentence matching. Replies
are short, in the language of the message, and start with ⚡ so you can tell they were handled locally.
Anything the fast path is not sure about goes to Claude unchanged.

It works in the app chat, on Discord and for voice memos (the router transcribes the memo first; a spoken
reply is attached as for a model reply). `/fast` lists the phrases, which intents are on and how often each
one ran since the start.

## What it understands

| Intent | Examples | Needs |
|---|---|---|
| `lights` | "turn off the kitchen light", "Licht im Arbeitszimmer aus", "dim the bedroom to 40%", "alle Lichter aus" | `smarthome` (Hue; light group aliases from `smarthome.aliases` too) |
| `shopping` | "milk and eggs on the shopping list", "Milch auf die Einkaufsliste", "add milk" | `kitchen` |
| `timers` | "timer 10 minutes", "Stell einen Timer für 5 Minuten" | app chat + `device_actions` (phone timer); elsewhere a reminder |
| `reminders` | "remind me in 20 minutes to call back", "Erinnere mich in 20 Minuten an den Ofen" | `reminders` (todos) |
| `stock` | "where is the rice in stock?", "Haben wir noch Eier?" | `kitchen` |
| `calendar` | "Dentist Tuesday 3 pm" (asks before saving) | a calendar, a channel with buttons |
| `notes`, `lists`, `ideas` | "note: ...", "add socks to the packing list", "idea: ..." | the feature of that name |
| `workouts` | "bench 3x8 @ 60" | `workouts` ([workouts.md](workouts.md)) |
| `settings` | "turn off voice replies" | `usersettings` ([settings.md](settings.md)) |

## When it falls through to Claude

The fast path runs only when exactly one action comes out of the message:

- The whole message must match a template; "Can you ...", questions with more in them, or several lines do not.
- Slot values are checked against live data. A room, zone or light must exist by name (a Hue name, or "all";
  two lights with the same name count as ambiguous). The stock lookup needs a product the kitchen knows.
- "add X" or "X on the list" without saying *shopping list* / *Einkaufsliste* only takes products the kitchen
  already knows.
- Extra clauses ("... and then ...", "und dann", a second time), more than 8 items, brightness above 100 %, or a
  timer/reminder longer than 24 h.
- Two templates reading the message differently, or a backend that cannot be reached during the lookup.

## Reminders and timers

"Remind me in 20 minutes" adds a timed todo. The reminders loop announces a todo created inside its own lead
window once, at its due time (`⏰ text (#id, 14:20)`), instead of right away, and never lists it as overdue. A
timer in the app chat goes to the phone's clock app, the same way as the `set_timer` tool. On other channels
it becomes such a reminder.

## Config

```yaml
fastpath:
  enabled: true        # default
  intents:             # each one defaults to true
    lights: true
    shopping: true
    timers: true
    reminders: true
    stock: true        # also: calendar, notes, lists, ideas, workouts, settings
```

An intent whose backend is off (no Hue, no kitchen, reminders disabled) is skipped automatically.

## Privacy and logs

Everything runs locally. The log gets only the intent name and the outcome (`fastpath lights: ok`), never the
message text.

## Adding phrases

Templates live in `src/personal_claude_assistant/fastpath/matcher.py`: `[optional]`, `(a|b)` alternatives and
`{slot}` slots (`room`, `onoff`, `pct`, `n`, `unit`, `items`, `product`, `what`). Add a positive case and a
near miss to `tests/test_fastpath.py`. For the weekly regression set (`regression/requests.yaml`), tag a
request with `fastpath: <intent>`; the test checks that the fast path answers it.

For other features: `Feature.intercepts()` returns async functions that may answer a plain-text message
before the agent (see docs/plugins.md).

## Party ("party party")

Its own small feature (`party/`, config `party`, off by default), answered before the agent like the fast path:

```yaml
party:
  enabled: true
  plugs: ["Christmas tree"]        # names from plugs.devices
  seconds: 15
  hue:
    lights: ["Lamp A", "Lamp B"]   # optional, exact names
    step_seconds: 2.5
    transition_seconds: 2.3
```

- "party party" (also "Hey Jarvis, party party", "Partei Partei") starts it, "party stop" / "stop the party" /
  "Party aus" ends it. The whole message must be the phrase. Again while it runs: longer, never twice.
- **Name only LED decoration.** A lamp with a heating bulb, a TV, a computer or anything with a motor does not
  belong there. Critical plugs and `http_ir` devices are refused.
- The relay is mechanical: one switch a second at most, 0.8 s of rest after each answer (a slow plug skips beats),
  60 seconds in all, 6 parties an hour. These limits are in `party/service.py`, not in the config.
- Hue lamps do not follow the beat. Each glides to a new strong colour per step, neighbours on different colours,
  brightness unchanged. If the bridge does not answer, the plugs party alone. Tune `step_seconds` and
  `transition_seconds` by eye.
- The states from before are saved on disk first and stay there until they are restored, so "stop", an error, a
  restart or a plug out of reach end the same way (up to 6 hours later). Somebody switching the plug through
  Jarvis ends the party, and that choice stays. A change of a Hue lamp during the party is lost.
- All instances of a machine share one party (lock and journal in `<root>/shared/locks/`). The plugs count as quiet
  meanwhile (`plugs/quiet.py`): no readings, rules or alerts, in every instance.
- Kiosk: messages from a shared display skip all intercepts except functions marked `kiosk_safe = True`: this one,
  the colour glide and "find Sam's phone" on the household's own instance (docs/kiosk.md "Find a phone").
- A colour glide on the same lamps waits for the party and goes on afterwards.

## Colour glide ("Farbverlauf")

A light mode for everyday use (`smarthome/glide.py`): colour lamps move softly from colour to colour, each to the
one its neighbour had, until somebody ends it. On whenever `smarthome` is:

```yaml
smarthome:
  glide:
    enabled: true
    lights: []             # what "colour glide" means without a name; empty = the colour lamps that are on
    hours: 6               # ends by itself
    night: "01:00-06:00"   # ends in this window when nobody has used it for an hour; "" = never
```

- **Start, change, end:** "colour glide", "colour glide ocean slow", "Farbverlauf Flur", "Farbverlauf an" /
  "Farbverlauf aus" (no model run; also at the kiosk), the tool `light_glide` in chat, the app's Home section, and
  `POST /home` (docs/app-api.md). The whole message must be the phrase; a lamp, room or group must be named exactly,
  anything else goes to Claude.
- **Palettes** (`smarthome/palettes.py`): candle-warm (default), sunset, ocean, forest, party. **Speeds:** slow
  (30 s per glide, default), medium (8 s), lively (2.5 s, as at the party).
- Of a room the colour lamps that are on take part, or all when none is. Brightness is never sent, so it can be
  changed meanwhile.
- **Any other choice ends it for that lamp and stays:** off, a colour, white, a scene, in Jarvis or elsewhere. Before
  a command the loop looks at the lamps (every 5 s, more often at the lively speed); a lamp that is off, has an effect or shows a colour
  the loop did not send has been changed by somebody. A lamp without power for 5 minutes (wall switch) counts as off.
  A colour picked in the Hue app that is nearly the one the lamp glides to at that moment is not noticed.
- Ended with "aus", by the time limit or the night, the lamps go back to how they were (colour, brightness, effect,
  off; a scene as a scene when all its lamps glided). A plug rule that switches the lamps on ends it, too.
- At most 4 requests a second to the bridge in all. With many lamps each glide takes longer. A bridge or lamp that
  does not answer is asked again after 5 s, then ever more rarely, up to a minute.
- `glide.json` next to the Hue credentials holds what glides and how it was before; `glide.lock` there makes sure one
  instance drives the lamps. After a restart it goes on.

**Why not a dynamic scene of the bridge?** A Hue scene belongs to one room or zone, brings its own brightness and has
only an abstract speed from 0 to 1, so it can neither keep each lamp's brightness, hand a colour on to the neighbour in
a set time, nor run on a single lamp or a light group. Effects such as prism run on each lamp for itself with fixed
colours, so the glide is always the loop's own.

## Calendar draft

"Dentist Tuesday 3 pm" / "Zahnarzt Dienstag 15 Uhr" (needs the calendar and a channel with buttons) shows the same Yes/No confirm card as the calendar tool; nothing is saved before Yes. Only short, plain phrases with a clear day and time match; anything else goes to Claude (`calendar_quick_add`, `calendar_week`).

## Notes

"note: ..." / "notiere: ..." (plain prefix, needs `notes.enabled`) saves the rest as a local note (`#tags` allowed); see `/notes`. Switch: `fastpath.intents.notes`.
"add socks to the packing list" / "Socken auf die Packliste" / "tick X on <list>" / "show <list>": only when that list exists (`/list`); the shopping list stays with the kitchen. Switch: `fastpath.intents.lists`.

## Light groups (`smarthome.aliases`)

```yaml
smarthome:
  aliases:
    TV lights: [Lamp A, Lamp B]   # light or room names
```

"turn on TV lights", "TV-Licht aus", "dim the TV lights to 30%" switch every member together (same state; a
member that cannot show a colour is skipped for colours). Matching ignores case, accents, articles and
"light/Licht". Members stay addressable by their own names, `smarthome.auto.arrive_rooms` / `leave_rooms`
accept aliases, scenes use the room the lights are in, and the app's home status shows one "alias" entry with
the member lights folded in (`docs/app-api.md`). On the admin instance, "call Lamp A and Lamp B together TV
lights" (tool `light_group`, or `/lightgroup TV lights = Lamp A, Lamp B`) saves the alias to the instance
overrides file with an Undo card; a restart reloads it from there.
