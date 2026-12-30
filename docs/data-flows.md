# What leaves the machine

Everything not listed here is computed and stored locally. Each row names the setting that turns the request
on and the code that builds it, so the list can be checked against the source. Every request also shows the
service the machine's public IP address; that is not repeated per row.

## Always (with the default config)

| To | What is sent | Setting · code |
| --- | --- | --- |
| Anthropic (through the Claude Code CLI) | Your message, the system prompt (persona files, memory notes), and the results of the tools the model calls. The text of a mail is sent when you open it for a summary or a draft, and once for an appointment mail the local parser cannot read (`mail_auto.appointment_model`), then with names, addresses, phone numbers, IBANs, street addresses and links replaced by placeholders. | `core/agent.py`, `mail_triage/redact.py` |
| Your chat channel (Discord, if enabled) | The replies, cards and notices the assistant posts. | `channels/` |
| Search engine: DuckDuckGo by default, Brave or your own SearXNG | The search query the model wrote. | `agent.web.search_backend` · `tools/web.py` |
| Any website | A plain GET for a page the model wants to read (generic User-Agent, public addresses only). | `agent.web.enabled` · `tools/web.py` |
| Open-Meteo | The city name once (geocoding, cached); the forecast request carries coordinates rounded to 2 decimals (about 1 km). | `routines.weather` · `routines/collectors.py` |
| TVmaze, OpenLigaDB | Names of the shows you follow; league, season and club of the teams you follow. | `interests`, `routines.football` · `interests/sources/tvmaze.py`, `football/client.py` |
| Yahoo Finance | Ticker symbols of your stocks and the text of a symbol search. Never amounts. | `routines.stocks`, portfolio commands · `portfolio/quotes.py` |
| frankfurter.app | A fixed "USD to your currency" rate request. No user data. | `credits.enabled` · `usage/credits.py` |

## Only when you turn the feature on

| To | What is sent | Setting · code |
| --- | --- | --- |
| Bright Sky (DWD warnings) | Coordinates rounded to 2 decimals. | `warnings.enabled` · `warnings/service.py` |
| Nominatim (OpenStreetMap) | Reverse lookup: coordinates rounded to 3 decimals (about 100 m). Forward lookup: the address text. | `location`, `parking`, `driving` · `location/geocode.py` |
| OSRM public router | Start and end of a car route, rounded to 3 decimals. Used when no TomTom key is set. | `driving.enabled` · `driving/keyless.py` |
| TomTom | The address text (geocoding) and route coordinates with 5 decimals, with your API key. | `driving.enabled` + key · `driving/client.py` |
| VRR EFA or transport.rest | The home and destination text, stop ids, and coordinates with 5 decimals for a trip. | `transit.enabled` · `transit/efa.py`, `transit/client.py` |
| Open Food Facts | The barcode you scanned. | `kitchen.enabled` + `kitchen.open_food_facts` · `kitchen/off.py` |
| OSV (osv.dev) | Names and versions of the Python packages in `uv.lock`. | `update_canary.enabled` · `update_canary/advisory.py` |
| Zepp, Lidl Plus, Spotify, Google Calendar | Your own login for that account; the data is read to this machine. Calendar writes happen only after you confirm. | the feature's own section · `health/zepp.py`, `lidl/`, `spotify/`, `calendar_g/` |
| Philips Hue discovery | An empty lookup request (finds the bridge in your network). | Hue pairing · `smarthome/hue.py` |
| Hugging Face | Download of the speech models you chose (their names), on first use. | voice messages, `tts` · `media/transcribe.py`, `tts/service.py` |
| GitHub | Download of the wake word model. | `kiosk.wake_word` · `kiosk/wake.py` |
| Map tiles: OpenStreetMap, or OpenTopoMap / HOT when you pick that map style | From the phone: the numbers of the map squares around a route or place. | route cards in the app · `ui/MapStyle.kt` |
| Google Maps | Start or destination of a trip, only when you tap the link on a card. | `driving/card.py` |
| Your own backup target | The backup, encrypted with `age` before it leaves. | `backup.offsite` · [backup-offsite.md](backup-offsite.md) |
| Your browser's push service | The notification, encrypted for your browser (title and the first 300 characters), plus the contact URI `notifications.vapid_subject`. | web push · `notify/notifier.py` |
| A newsletter's sender | One "unsubscribe" POST to the address from the mail's header, after you confirmed; never to a private network address. | Post tab · `mail_triage/unsubscribe.py` |

## Kept local on purpose

- Logs mask tokens, passwords, mail addresses and IBANs when they are written; request lines of the HTTP
  library (which would hold coordinates and calendar ids) are not logged.
- Text that goes to chat or into a debug bundle additionally hides the home folder, precise coordinates,
  international phone numbers and hardware addresses; the bundle's config dump shows personal settings as `<set>` or
  `<n entries>`.
- Speech-to-text, text-to-speech, mail sorting (headers only), document indexing and all databases run and
  stay on the machine. No other person's Jarvis gets your location, not even "home" or "away".
