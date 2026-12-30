# Jarvis

Jarvis is a personal assistant for a household that runs on your own computer. You talk to it from an Android app, a
wall display or Discord; it uses Claude to understand and answer, and keeps your lists, plans and notes at home.

<picture>
  <source media="(prefers-color-scheme: light)" srcset="docs/images/hero-light.webp">
  <img src="docs/images/hero.webp" alt="A wall display with an orb and a picture of the living room whose lamps are lit, next to two phones: the app's start page and the same tiles as a home screen widget">
</picture>

<sub>Every picture on this page shows an invented household (Alex and Sam), never real data.</sub>

[What it does](#what-it-does) · [Is it for you?](#is-it-for-you) · [Quick start](#quick-start) ·
[How it works](#how-it-works) · [Privacy](#privacy) · [Documentation](#documentation)

[![CI](https://github.com/FloHimself5/personal_claude_assistant/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/FloHimself5/personal_claude_assistant/actions/workflows/ci.yml)
[![License: AGPL-3.0](https://img.shields.io/badge/license-AGPL--3.0-blue)](LICENSE)

## What it does

### Answers, and gets small things done

Type or talk. An answer can bring a card with it: a route, a list to tick off, a report. Simple requests such as "add
milk to the shopping list", "kitchen light off" or "timer 10 minutes" are handled on your computer, without Claude.

| Ask a question | Add to the shopping list | Talk from the home screen |
|:---:|:---:|:---:|
| <picture><source media="(prefers-reduced-motion: reduce)" srcset="docs/images/ask-still.webp"><img src="docs/images/ask.webp" width="250" alt="Video: a typed question about when to leave, the answer appears, then a card with the route"></picture> | <picture><source media="(prefers-reduced-motion: reduce)" srcset="docs/images/shopping-still.webp"><img src="docs/images/shopping.webp" width="250" alt="Video: typing Add milk to the shopping list, then the kitchen page with milk on the list"></picture> | <img src="docs/images/app-talk.webp" width="250" alt="A sheet over the phone's home screen with a spoken question and its answer"> |

### Keeps track of your day

My day shows when to leave, appointments, to-dos, the weather and what waits for you. A morning briefing, an evening
summary and a weekly review can arrive by themselves. Reminders work without Claude.

Jarvis can also do things on its own, or hand longer jobs to helper agents (your own Claude Code project folders). For
each kind of thing you choose: off, ask me, tell me, or do it quietly. When a helper wants something its rules
do not allow, such as sending a mail, the request waits for you in the inbox.

| My day | Inbox with a request | Home |
|:---:|:---:|:---:|
| <img src="docs/images/app-today.webp" width="250" alt="My day: when to leave, weather, appointments, to-dos and what waits for a decision"> | <img src="docs/images/app-inbox.webp" width="250" alt="Inbox: a helper agent asks to send an email, with Allow and Deny buttons"> | <picture><source media="(prefers-reduced-motion: reduce)" srcset="docs/images/app-lamp-still.webp"><img src="docs/images/app-lamp.webp" width="250" alt="Video: tapping the lamps in the picture of the living room switches them off and on"></picture> |

### Helps run the household

- **Kitchen:** a shared shopping list and dinner plan, what is in stock, recipes from links, photos or PDFs.
- **Money:** shared expenses, who owes whom, contracts with their notice dates.
- **Home:** Philips Hue lights and Shelly plugs, also from a picture of the room.
- **Papers:** scan a letter; Jarvis finds the deadline and reminds you once you have confirmed it.
- **For yourself:** workouts with a rest timer, French flashcards, sleep and steps from Health Connect.

| Recipes | Money | A workout |
|:---:|:---:|:---:|
| <img src="docs/images/app-kitchen.webp" width="250" alt="Recipe list that shows which dishes can be cooked with what is at home"> | <img src="docs/images/app-money.webp" width="250" alt="Money page: who owes whom, and this month's spending by category"> | <picture><source media="(prefers-reduced-motion: reduce)" srcset="docs/images/workout-still.webp"><img src="docs/images/workout.webp" width="250" alt="Video: ticking off two sets, a rest timer starts after each"></picture> |

Each person has their own Jarvis with their own data on the same computer, and shares only what both chose to share.

### Hangs on the wall

An old tablet, laptop, handheld PC or a 7 inch Raspberry Pi display can show the kiosk page. Hold the orb and speak,
or tap a tile. A shared screen has limited rights: no mail, money, health or calendar. When nobody uses it, it
shows a clock and the sky outside: clouds and rain by day, the real stars at night.

<picture><source media="(prefers-reduced-motion: reduce)" srcset="docs/images/kiosk-tiles-still.webp"><img src="docs/images/kiosk-tiles.webp" alt="Video of the kiosk: the lights tile grows into a panel, a lamp is switched, then the shopping list opens"></picture>

![The kiosk at night: a large clock in front of a night sky with constellations](docs/images/kiosk-night.webp)

The screen can hang on the server itself or on another machine. How to set one up: [docs/kiosk.md](docs/kiosk.md).

### Runs on a small home server

A computer that stays on is enough: the author's household uses a Steam Deck in a corner
([docs/steamdeck.md](docs/steamdeck.md)). A Raspberry Pi 4 or 5 with a 64-bit system should work, all parts exist for
it, but nobody has reported a run yet. One command updates the server and goes back by itself if the new version does
not start; every night there is a backup, and after a power cut Jarvis says so and catches up.

### Shows what it is doing

A web dashboard lists running jobs, errors and how much of your Claude plan is used. On a Mac there is also a small
window and menu bar item for whoever looks after the server.

<picture><source media="(prefers-color-scheme: light)" srcset="docs/images/dashboard-light.webp"><img src="docs/images/dashboard-dark.webp" alt="Web dashboard with Claude plan usage, running tasks and today's appointments"></picture>

The full list is in [docs/features.md](docs/features.md). Most connections and devices are off until you set them up.

## Is it for you?

**You need**

- a computer that is always on: a Mac with Apple Silicon or a Linux machine. The author's household runs it on a Steam
  Deck. The program with its packages takes about 2 GB, local speech recognition up to 2 GB more;
- access to Claude, which costs money (next paragraph);
- an Android phone (10 or newer) for the app. There is no iPhone app and nothing in the Play Store. Discord works
  without the app;
- some comfort with a terminal and a long configuration file.

**What it costs.** The software is free. Claude is not: you use your own Anthropic API key, billed per use, or sign in
with your own Claude subscription, whose limits Jarvis then uses up together with your other Claude use. The
[Agent SDK documentation](https://code.claude.com/docs/en/agent-sdk/overview) tells developers to use API keys, and
[plan limits](https://code.claude.com/docs/en/legal-and-compliance) assume ordinary use by one person, so
read Anthropic's terms before you rely on a subscription. Limits per message, per day and per job are in the
configuration. Weather, transit, maps and the private network work with free services.

**Status: version 0.8, one author, one household.** It is used every day, changes often and comes without support.
What is rough:

- Setting it up takes an evening, and some settings exist only in the configuration file.
- Windows is untested. Docker has been tried only briefly ([docs/platforms.md](docs/platforms.md)).
- Texts are in German and English. Transit covers a German network by default, weather warnings only Germany.
- Some connections are unofficial and can break (Zepp, Lidl Plus; both are off).

## Quick start

For macOS and Linux. You need git, [uv](https://docs.astral.sh/uv/) (it brings its own Python if yours is older than
3.12) and, for voice, ffmpeg. Discord is not needed.

**1. Get it**

```sh
git clone https://github.com/FloHimself5/personal_claude_assistant.git
cd personal_claude_assistant
uv sync                                  # Linux with voice: uv sync --extra voice
cp config.example.yaml config.yaml
cp .env.example .env
cp -r workspace.example workspace        # personality and memory, plain text files
```

**2. Sign in to Claude.** Opens the browser; or put an `ANTHROPIC_API_KEY` into `.env` instead:

```sh
uv run jarvis-claude auth login
```

**3. Start it**

```sh
uv run assistant -v
```

`http://127.0.0.1:8787/healthz` should answer `{"ok":true,"ready":true}`. The dashboard opens with
`http://127.0.0.1:8787/login?token=...`; the token is the content of `data/dashboard_token`. It shows status and lists;
to talk to Jarvis you need the app, a kiosk page or Discord.

**4. Make it reachable for the phone.** Install [Tailscale](https://tailscale.com) on the computer and the phone, with
the same account. Then, on the computer:

```sh
tailscale serve --bg 8787                # prints a private https address
```

Put that address into `config.yaml` as `public_url` under `dashboard:` and restart Jarvis. Jarvis changes
nothing in Tailscale by itself unless you switch that on (`connectivity` in the same file).

**5. Get the app and pair it.** Build it with `cd android && ./gradlew assembleDebug` and install it
([android/README.md](android/README.md)); there is no ready-made download. Then scan the code that this shows:

```sh
uv run app-pair
```

**6. Keep it running:** `python3 scripts/install_service.py` starts it at login and after a crash.

**Without a phone:** `uv run assistant kiosk create Kitchen` prints a code for the kiosk page at
`http://127.0.0.1:8787/kiosk`, where you can type and speak. **With Discord:** [docs/setup.md](docs/setup.md).
**With Docker:** it needs a few steps before `docker compose up`, see [docs/platforms.md](docs/platforms.md#docker).
**Only looking:** `scripts/screenshots/run_kiosk_demo.sh` opens the kiosk with invented data, without Claude (macOS with
Chrome, after `uv sync`).

## How it works

```mermaid
flowchart LR
    APP["Android app"]
    KIOSK["Wall kiosk"]
    WEB["Dashboard, Mac app"]
    DC["Discord (optional)"]

    subgraph HOME["Your always-on computer"]
        J["Jarvis<br/>one Python program per person"]
        L["Fast path, reminders,<br/>speech: plain local code"]
        DB[("Your data<br/>SQLite and Markdown")]
        AG["Helper agents<br/>your project folders"]
    end

    DEV["Lights and plugs"]
    CL(["Claude"])
    SV(["Services you switch on<br/>calendar, transit, mail"])

    APP -->|private network| J
    KIOSK -->|private network| J
    WEB --> J
    DC --> J
    J --- L
    J --- DB
    J --> AG
    J --> DEV
    J --> CL
    AG --> CL
    J --> SV
```

- **The server** is one Python program per person (FastAPI, SQLite, the
  [Claude Agent SDK](https://github.com/anthropics/claude-agent-sdk-python)). A message is first checked against local
  rules; only what they do not cover goes to Claude, which can then use Jarvis's own tools but has no shell.
- **The app** (Kotlin, Jetpack Compose) keeps a copy of what it last loaded and a queue of changes, so lists, notes and
  workouts also work without a connection. New versions come from your server, after one tap on Update.
- **Between them** is a private [Tailscale](https://tailscale.com) network. Jarvis listens only on its own machine;
  there is no public address and no server of this project in between.
- **Everything is a feature:** a small package with its tools, commands and pages, which can be switched off or added.

More: [docs/architecture.md](docs/architecture.md).

## Privacy

**Stays at home:** the databases, files, photos, logs and backups. Speech is turned into text on your computer; the
phone's own dictation uses the phone's recogniser. There is no telemetry. Nobody's location is shown to another person.

**Goes to Claude (Anthropic)** when Claude is asked something:

- your message, the personality files and a short selection of memory notes;
- the results of the tools Claude uses. If you ask about your week, your appointments are sent; if you ask about your
  sleep, those numbers are;
- the facts of a briefing, so Claude can put them into words, and at night the new notes, to tidy up the memory;
- photos and documents you send to it. Position and device details are removed from photos first;
- a mail when you open it for a summary or a draft, and an appointment mail the local rules cannot read. Names,
  addresses, phone and account numbers and links are replaced first. A helper agent you set up for mail reads what
  you allow it to read.

**Goes to other services** only for what you use: the words of a web search, a rough position for the weather, start
and end of a trip, a barcode for the product name. If you use Discord, your messages there pass through Discord.
[docs/data-flows.md](docs/data-flows.md) lists every service with its setting and the code behind it.

If your appointments, notes or health data must never reach Anthropic, this project is not for you: without Claude only
the lists, reminders and pages remain. How access, secrets and helper agents are restricted:
[docs/security.md](docs/security.md).

## Documentation

[docs/README.md](docs/README.md) lists everything by what you want to do. The most used pages:

| I want to | Page |
|---|---|
| install it, with Discord or on another system | [setup](docs/setup.md), [platforms](docs/platforms.md) |
| see everything it can do | [features](docs/features.md) |
| set up a wall display | [kiosk](docs/kiosk.md) |
| add a second person | [instances](docs/instances.md) |
| update, back up, restore | [updating](docs/updating.md), [restore](docs/restore.md) |
| know what leaves the house | [data flows](docs/data-flows.md), [security](docs/security.md) |
| understand or extend the code | [architecture](docs/architecture.md), [plugins](docs/plugins.md), [CONTRIBUTING](CONTRIBUTING.md) |
| see what changed and what is planned | [CHANGELOG](CHANGELOG.md), [PLAN](PLAN.md) |

<!-- readme-for: 0.8 -->
<!-- auto:stats -->
Version **0.8.17** (Android app 0.8.17) · 55 pluggable built-in features · about 187 MCP tools · about 4201 tests
<!-- /auto:stats -->

## License

Copyright (C) 2026 FloHimself5. [GNU Affero General Public License v3.0](LICENSE) (AGPL-3.0-only): you may use, change
and share it, also commercially, as long as any version you distribute or offer over a network is released under the
same license. For closed-source use, open an issue to ask for a commercial license.

Built with the Claude Agent SDK by Anthropic; this is an independent project, not made or endorsed by Anthropic. It uses
open data and services from Open Food Facts, Open-Meteo, Bright Sky (DWD), OpenStreetMap, OpenLigaDB and transport.rest,
and the projects Whisper, mlx-whisper, Piper and openWakeWord. Fonts, models and data have licences of their own; the
"Hey Jarvis" model is not for commercial use ([THIRD_PARTY.md](THIRD_PARTY.md)).
