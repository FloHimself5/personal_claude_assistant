# Settings from chat

Jarvis can read and change the user's settings, or point to exactly where to change them
(`usersettings/`, config section `usersettings`, on by default).

- **Tools:** `settings_get` (list or read one), `settings_set` (change one), `settings_where` (post where to change
  it by hand). Keys or plain names work ("voice.replies", "text-to-speech", "dark mode").
- **Fast path:** plain on/off phrases run without a model turn: "Sprachausgabe aus", "turn off voice replies",
  "dark mode on", "enable the journal prompt" (`fastpath.intents.settings`). "Voice replies on" sets the default
  (speak when spoken to); "always read replies aloud" goes through Claude.
- **`/settings`** lists everything, grouped by tier.

## Tiers (usersettings/catalog.py)
| tier | what happens | examples |
|---|---|---|
| change | done at once; reply "set X to Y; undo?" with a durable Undo button | spoken replies, auto-play, theme, accent, map style, quiet hours, digests, briefing times, journal prompt, weekly cards, fast-path intents |
| ask | a Yes/No card first, the change runs on Yes | app language, Health Connect write, morning briefing on/off, feature toggles (admin) |
| refer | never changed from chat; Jarvis posts where | permissions, pairing, accounts and logins, location sharing, background connection, admin settings (models, budget, sub-agents), another person's instance |

On a **user-role instance** the admin-only settings (feature toggles, permissions) are refer-only and name the admin.

## Where changes go
- **App settings** go to the phone as the `settings.set` command (docs/app-api.md, command protocol); the app applies
  only its allow-list and acks the new value. If no app is online, the reply says so and gives the path.
- **Server, live:** spoken replies (per chat, like `/speak`), quiet hours and digest times (`app_settings.json`, read
  by the notice gate on every check).
- **Server, overlay:** everything else is written to `admin.overrides.yaml` (validated, merged at load). The reply
  says "takes effect after a restart"; an admin instance gets a "Restart now" button (same path as `/restart`).
  Overlay changes get an audit line in the admin console.

## Deep links
Every setting with an app page carries `jarvis://open/<page>[/<section>]`; the app reply shows
"Open settings → Notifications", Discord shows the plain path ("More → Settings → Notifications → Spoken replies").
