# Changelog

## 0.4.6 (2026-12-11)
- **More**: the update row now shows the installed app version ("App-Version 0.4.6").

## 0.4.5 (2026-12-11)
- **Notifications v2 (app)**: three channels by tier (Jetzt handeln / Für dich / Irgendwann; the old Alerts/Messages channels are removed on upgrade). Titles and bodies come from the notice, no generic Reply chip; approvals with all three buttons (Deny in red), reminders with Erledigt / Snooze 30 min / Morgen, the briefing as three lines with Tag planen / Anhören / Öffnen, the learning quiz with an inline answer field.
- Sub-agent questions and results are conversations (one Person per agent) with inline reply to that task; one silent ongoing progress notification per task; grouping per channel with a summary; lock screen shows content only for time-critical and safety items; taps open Today / Learn / Money / chat.
- **Settings**: Benachrichtigungen has "Test senden" and a link to the Android channel settings per channel.
- **Server**: `POST /chat` accepts an optional `reply_to` message id (answers a sub-agent's question).

## 0.4.4 (2026-12-11)
- **App self-update**: the app checks `GET /app/update` on start/resume (at most every 6 h) and shows "Update x.y.z bereit" on Today and under More. Installieren downloads with progress, verifies the sha256 and installs through the system installer (no adb); "Spaeter" hides the banner for 24 h. Optional quiet notification (off by default).
- **Server**: `GET /app/update` and `GET /app/apk` (device auth), `app.app_update: {enabled, apk_path}`.

## 0.4.3 (2026-12-11)
- **Learn**: new Vokabeln tab: search (French, English, German; accent-insensitive), status chips (Alle/Neu/Lernen/Gelernt/Faellig with counts), source chips (Lektion/Alltag/Fehler), word sheet with all three languages and a speaker, and select mode with "Diese ueben" (picked words come first in the next session). EN/DE switch for the language shown under the French word.
- **Server**: `GET /learn/vocab`, `POST /learn/practice`, cards carry an English meaning (old cards are filled by one batched, bare-words-only model call), `base_language` learn setting.

## 0.4.0 (2026-12-11)
Server and Android app now share one version.

- **Shared expenses**: a Tricount-style ledger between instances (splits, settle-up, recurring costs, trips, natural-language entry, CSV export), one-time Tricount/CSV importer with a balance check, analysis (sort/filter, breakdowns, top, recurring, recategorizer), `/money` commands and a dashboard page.
- **App**: Money tab (balance, add, settle, entries, analysis charts) and a customizable bottom bar (pin sections or keep them in More).
- **Us**: couple share point with a hard privacy wall, surprise mode, important dates with countdowns, appreciation notes.
- **Portability**: optional extras, systemd/Windows services, keyring secrets, Docker image and bootstrap scripts (see `docs/platforms.md`).
- **Also since 0.3**: Ask Jarvis widget, device actions, Spotify, inside jokes, learning (French), new icon, README screenshots and demo GIF.
