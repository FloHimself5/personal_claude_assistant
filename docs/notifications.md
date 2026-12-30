# Notifications

Every proactive message (reminders, briefings, approvals, alerts, results) is posted with a **kind**, from which
a **tier** follows. Code: `core/notice.py` (kinds, tiers, fixed texts), `core/noticegate.py` (quiet hours and
digests), `core/notify.py` (routing), `notifications/feature.py` (the digest loop).

## Kinds and tiers

| Kind | Default tier | Meaning |
|---|---|---|
| `needs_you` | act_now | An approval or a question that blocks a running job |
| `time_critical` | act_now | Leave-by, an actionable error |
| `safety` | act_now | Warnings (weather, security check findings, backup or disk trouble) |
| `conversation` | for_you | A reply or a result that someone is waiting for |
| `report` | whenever | Briefings and other reports, quiet one-liners |
| `nudge` | whenever | Soft hints |
| `progress` | whenever | One silent progress entry per sub-agent job |

A producer may override the tier (the briefing is a `report` with tier `for_you`). The severity ladder
(`ladder()`) maps problems to kinds: only safety and actionable errors are act_now; limits, minor warnings and the
self-check are a `report` that waits for a digest.

On Android the tiers are three notification channels (act now / for you / whenever); the lock screen shows
content only for time-critical and safety items. A tap opens a deep link: `today`, `learn`, `money`, `chat`,
`route` or `task:<id>`.

## Quiet hours

`notifications.quiet: "22:00-07:00"` (the window may wrap midnight; empty = off). During it only `safety`,
`needs_you` and reminders the user set for a certain time (`Notice.rings`: to-dos with a time or a "remind me at",
not the morning list and not times an automation set) get through. Everything else is held; the briefing's "while you slept" block takes the held items, the
rest is released as one digest 30 minutes after quiet hours end. Held items are kept for at most 36 hours. The app
can edit the window and the digest times (Settings > Notifications); that choice is stored in
`app_settings.json` and beats the config, live (`GET/POST /api/v1/app/notifications`, `docs/app-api.md`).

## Digests

`notifications.digests: ["12:30", "18:30"]`. Outside quiet hours, `report` and `nudge` items in the whenever tier
that have no buttons are collected and posted at the next digest time as one message (at most 12 lines, then
"and N more"). An empty digest sends nothing. Without digest times these items are posted immediately.

## Driving

While the app reports that the car Bluetooth is connected (`core/driving.py`, `POST /api/v1/context/driving`,
expires after 6 h), `for_you` and `whenever` notices are held and released as one digest when driving ends.
Safety, time-critical, approvals and conversation replies still pass.

## Routing

- `notify.target` (`app`, `discord`, `both`) picks where proactive posts go; it is resolved on every post, so
  pairing the app later needs no restart. When the app receives a notice, other targets get a silent copy.
- `audience="system"` marks a system notice (errors, security, backup, doctor). On a user instance it goes to the
  admin through the messages share point instead of the user (`docs/instances.md`, Roles).
- Web push (the dashboard PWA) sends only kinds listed in `notifications.push_kinds`.

## Language

`notifications.language` (`de` or `en`, default `de`) sets titles and buttons of fixed system texts. The app's
language setting (`POST /api/v1/app/settings`) is preferred when set. Learning content is never translated here.
