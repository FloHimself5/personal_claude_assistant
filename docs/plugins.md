# Writing a feature / plugin

A feature is one `Feature` subclass (`src/personal_claude_assistant/core/feature.py`). It declares what it
contributes; the wiring loops over the enabled, registered features and merges the contributions into the
same places the built-in features use. Override only what you need; everything defaults to a no-op.

| Method / attribute | Contributes |
|---|---|
| `name`, `config_model`, `config_section`, `after` | registry key, config validation, build order |
| `enabled(cfg)`, `build(ctx, cfg)` | on/off (default: `cfg.enabled`), the service (return `None` = unavailable) |
| `prompt()` | a system-prompt fragment |
| `mcp_servers()` | always-attached MCP servers: `name -> (server, tool names)` |
| `turn_servers(chat)` | per-turn servers for one chat (`ChatRef`), e.g. tools that post cards |
| `commands()` | direct `/commands` (no model turn) |
| `api_routes(router, deps)` | phone-API routes under `/api/v1`, guard with `Depends(deps.auth)` |
| `app_capability` | key set to `true` in the `/api/v1/status` `features` map |
| `dashboard_panels()` | dashboard panels (collected into `DashboardContext.panels`) |
| `collectors()` | briefing collectors by name (`routines/collectors.py` style) |
| `background()` | async tasks `run(stop: asyncio.Event)`; cancelled on shutdown |
| `doctor_checks()` | `/doctor` checks |
| `incoming_hooks()`, `reply_hooks()` | before routing / after a model reply was posted |
| `intercepts()` | answer a plain-text message locally before the agent: `async (msg) -> str \| OutgoingMessage \| None` (None = not handled); used by the fast path (docs/fastpath.md) |
| `turn_context(chat_key, now)` | a line prepended to each user turn (async; like the day-context line) |
| `started(ctx)`, `close()` | the agent exists (`ctx.agent`) / shutdown (reverse build order) |
| `share_point` | name used when instances share this feature's data |

A failing method is logged and skipped; it never takes the assistant down. A clash with a built-in MCP server
or command keeps the built-in. A feature reaches another feature's service with `ctx.get("location")`
(`None` when off); list it in `after` to be built later.

## Minimal example

```python
# hello_feature.py
import asyncio
from claude_agent_sdk import create_sdk_mcp_server, tool
from personal_claude_assistant.core.feature import Feature


@tool("hello", "Greet someone", {"who": str})
async def hello(args):
    return {"content": [{"type": "text", "text": f"Hello {args['who']}!"}]}


class Hello(Feature):
    name = "hello"  # config: plugins.hello

    def mcp_servers(self):
        return {"hello": (create_sdk_mcp_server("hello", tools=[hello]), ["mcp__hello__hello"])}

    def commands(self):
        async def hi(msg, arg):
            return f"Hello {arg or 'world'}!"

        return {"hi": hi}

    def background(self):
        async def run(stop: asyncio.Event):
            await stop.wait()  # periodic work goes here

        return [run]
```

Enable it in `config.yaml` (third-party config lives under `plugins:`; a `config_model` Pydantic class
validates it, otherwise you get the raw dict):

```yaml
plugins:
  hello:
    enabled: true
```

## Registering

- **Built-in:** add `"package.module:Class"` to `BUILTIN` in `core/features_registry.py` and give the feature
  its own package. Built-in config keeps its top-level section (`config_section = "kitchen"`).
- **Third party (installed package):** publish an entry point in the group
  `personal_claude_assistant.features`; it may point at the class or an instance:

  ```toml
  [project.entry-points."personal_claude_assistant.features"]
  hello = "hello_feature:Hello"
  ```

  A plugin that fails to import is logged and skipped.
- **Tests / embedding:** `features_registry.register(Hello())`.

Test a feature with a tiny fake registered the way `tests/test_features.py` and the boot variant in
`tests/test_app_boot.py` do. Never use real network in tests.

## Autonomy: actions Jarvis does on its own

Anything a feature does without being asked goes through one policy (`core/autonomy.py`) and one log
(`core/donelog.py`, the app's "Jarvis did" feed, docs/app-api.md). Register a kind with its inverse and propose
the action; the policy picks the level (config `autonomy.levels`, capped by the kind and the hard-never list),
applies the kill switch (`/auto off`), token budget and 5-hour window (`uses_model=True`), and quiet hours /
driving for the "tell" line:

```python
from personal_claude_assistant.core.autonomy import ActionKind, register_kind
from personal_claude_assistant.core.autonomy_service import autonomy

register_kind(
    ActionKind(
        "kitchen.shopping_add",
        reversible=True,
        max_level="silent",
        default_level="tell",
        title="Add to the shopping list",
    ),
    do=add_item,
    undo=remove_item,
)

if (auto := autonomy()) is not None:  # None while autonomy.enabled is false
    await auto.propose("kitchen.shopping_add", {"item": "milk"}, title="Milk is out: added to the list")
```

`do(payload)` may return `{"undo": {...}}` for the inverse (default: the same payload). Kinds without an inverse
stop at `ask` unless `harmless=True`. Events to trigger on come from `core/events.bus()` (e.g. `ZoneEvent`).
Mail automations (`mail_auto/`) are the reference for event-driven kinds: `mail_triage` publishes `MailArrived` /
`MailMoved` (ids only) and `mail_auto` turns them into `mail.*` proposals (parsing local, payloads without mail
text; `mail.reply_draft` declares `risks=("send_external",)` and so never gets past `ask`).
Home lights (`smarthome/automations.py`, `smarthome.auto` config): `smarthome.arrive_lights_on` (home zone entered
between sunset and 01:00, sunset computed locally in `smarthome/sun.py`) and `smarthome.leave_lights_off` (you left
and the partner's `us` presence state is not "home"); both undo to the saved on/brightness state, and a claim file
next to the Hue credentials keeps a shared home from being switched twice.
Background work that may wait calls `await usage_gate().wait("label")` (core/usage_gate.py) before a model run.
Every `background()` task runs supervised (core/supervise.py): a crash restarts it after 1/5/15 min, at most 3
times an hour, then a notice goes to the admin.

Money and paperwork kinds: `expenses.receipt_expense` (silent; a grocery receipt from the Lidl sync or a receipt
photo becomes an expense split by the group's usual rule, undo deletes it; the photo's lines also go through
`kitchen.receipt_apply`), `expenses.price_change` (tell; a recurring amount differs from its last 3 equal
occurrences, undo = dismiss), `contracts.cancel_letter` (ask; notice deadline within 30 days and the contract's
note says cancel/unused: a text draft in the library's paperwork folder, never sent, undo = trash) and
`paperwork.file_scan` (tell; a scan with confidence >= `paperwork.auto_file_confidence` files itself, undo = back
to the confirm queue).
Calendar and travel kinds (`travel_auto/`, default "tell"): `travel.block` (Travel block before own events away; moves with the event), `travel.commute_check` (one line only when the commute is off), `travel.trip_prep` (packing list + todos ~3 days before a multi-day trip), `birthdays.gift_prep` (gift-idea todo ~10 days before; local ideas first, one generic model call only within budget). Config: `travel_auto:`.

Built-in kinds for ops: `backup.disk_tidy` (tell; rotated logs, voice cache, partial downloads, backups beyond
retention move to `<data>/.tidy_trash` for 24 h = the undo, then purge; triggered by the disk watch or weekly) and
`update_canary.security_update` (ask; a locked dependency with a known fix (OSV lookup, names + versions only,
`update_canary.security_hours`) runs the canary at once, the card shows package, severity and the test result,
Do it = Apply, Skip keeps the tested branch).

## First migrated feature: parking

`parking/feature.py` (`ParkingFeature`, registered in `BUILTIN`) is the reference for a built-in with a service,
a tool, a command, API routes and a share point. It replaced the hand wiring (`wiring/parking.py`,
`App.parking`, the `parking=` kwargs through `web.py`/`api.py`):

| Contribution point | What parking does |
|---|---|
| `config_section = "parking"`, `build()` | builds `ParkingService` + `ParkingStore` from `ctx.get("location"/"driving"/"calendar")`, `ctx.alert` |
| `prompt()`, `turn_servers(chat)` | prompt fragment; `where_did_i_park` per turn (it posts a card to that chat) |
| `commands()` | `/park` |
| `api_routes(router, deps)` | `POST /car/event`, `GET /car/parking` with the device auth `deps.auth` |
| `app_capability = "parking"` | `features.parking` in `/status` |
| `share_point = "car"` | members of `shared.car` use `<root>/shared/car/parking.db` |
| `close()` | closes the db |

Routes use the real FastAPI types at module level (no `from __future__ import annotations` in that module),
otherwise FastAPI cannot resolve the `Annotated[..., Depends(deps.auth)]` parameters of the nested handlers.

## Second migrated feature: tts

`tts/feature.py` (`TtsFeature`) shows the hook points parking does not use. It removed the `speaker=` router
kwarg, `App.speaker`, `_make_tts` and the hard-coded `tts` status flag; `core/` no longer imports `tts`
(`tests/test_features.py` enforces it):

| Contribution point | What tts does |
|---|---|
| `config_section = "tts"`, `build()` | `TtsService` (Piper, cache, per-chat mode) under `data/tts` |
| `commands()` | `/speak on\|off\|voice` |
| `incoming_hooks()` | marks the chat when the (transcribed) message has `voice=True`; the router runs hooks after voice transcription |
| `reply_hooks()` | synthesizes in the background and calls the channel's generic `attach_audio` on the posted message |
| `app_capability = "tts"` | `features.tts` in `/status` |
| `close()` | waits for pending synthesis |

The learning feature keeps using `tts.text` helpers (`pick_language`, word lists) directly.

### Learning safety

Immersion only changes the language of Jarvis's own reply text to the user, and only on user turns (chat, voice) plus
the briefing line. It is never applied to, and never translates:

- tool arguments, file contents, todos, shopping items, calendar events, saved notes and memory
- sub-agent briefs, reports and job-hunt cards, approvals and questions from agents
- errors, alerts, doctor and connectivity messages, mail summaries
- messages to or from other people or the other instance, inside-joke notices
- timers, alarms, reminders (medication), device, Spotify and home-control confirmations
- the debugger, memory upkeep and routines' internal one-shots (they are not user turns)
- widgets and app API payloads (German unless the `widgets` surface is on); TTS picks the French voice only when the reply text is French

Rules: `learning.immersion.rescue: false` always wins over the stored setting (logged when they differ), the
streak rescue ends at local midnight, `/learn off today` or "heute kein Französisch" works at any time including
mid-rescue, and each instance keeps its own `learning.db`.

## Plugs: IR/RF devices (`provider: http_ir`)

A plug device with `provider: http_ir` is an IR/RF blaster reached over HTTP (Tasmota `IRsend`, a Broadlink
REST bridge, ...). `host` is the blaster; `commands` maps `on`/`off`/`toggle` to a learned-code request
(`"/path?query"` for GET, or `{method, path, json}`). There is no state feedback: the state shown is what
Jarvis last sent (starts "off"), and no power readings exist. With only `toggle` configured, on/off send it
only when the optimistic state differs. Example in `config.example.yaml`. MQTT blasters are not supported
(would need a new dependency).
