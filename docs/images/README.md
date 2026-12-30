# Pictures and videos

Every file here is made by one command from an invented household (Alex and Sam, the town of Tidewick) without a
network connection. The living room is a drawn one too (`scripts/screenshots/demo_room/`).

```
uv run python scripts/screenshots/make_media.py --sheet /tmp/all-pictures.png
```

`--skip-app` leaves out the phone (no emulator), `--skip-web` the kiosk and the web pages, `--only home,lamp` takes single
app steps. Look at every picture before you commit it. What it needs is in the header of that script.

A video is an animated WebP that plays by itself; `<name>-still.webp` is its last frame, for readers who prefer no motion:

```html
<picture><source media="(prefers-reduced-motion: reduce)" srcset="docs/images/ask-still.webp"><img src="docs/images/ask.webp" alt="..."></picture>
```

## Whole page

| File | Shows | Alt text |
|---|---|---|
| `hero.webp`, `hero-light.webp` | Kiosk with the living room, start page, board widget; for GitHub's dark and light theme | A wall display with an orb and a picture of the living room whose lamps are lit, next to two phones: the app's start page and the same tiles as a home screen widget |
| `social-preview.png` | Name, icon and the kiosk, 1280x640; uploaded by hand under Settings > Social preview | Jarvis: your own assistant, on your own computer |

## App

| File | Shows | Alt text |
|---|---|---|
| `app-front.webp` | Start page | Start page of the app: the orb, one sentence about when to leave, and tiles for the day, kitchen, home, training, money and lists |
| `app-today.webp` | My day | My day: when to leave, weather, appointments, to-dos and this week |
| `app-chat.webp` | Chat with a route card | Chat: a question about the day, the answer and a card with the route |
| `app-home.webp` | Home with the room | Home page with a picture of the living room whose lamps can be tapped, and switches below |
| `app-kitchen.webp` | Recipes | Recipe list that shows which dishes can be cooked with what is at home |
| `app-money.webp` | Shared expenses | Money page: who owes whom, and this month's spending by category |
| `app-training.webp` | Suggested workout | Training page with the suggested workout and the saved plans |
| `app-workout.webp` | Running workout | A running workout: two sets ticked off and a rest timer |
| `app-learn.webp` | French progress | Learning progress: activity of twelve weeks, levels and the cards due next |
| `app-inbox.webp` | Requests of a helper agent | Inbox: a helper agent asks to send an email, with Allow and Deny buttons |
| `app-widgets.webp` | Board widget | Android home screen with the Jarvis board: the orb, a sentence and four tiles |
| `app-talk.webp` | Question over the home screen | A sheet over the phone's home screen with a typed question and its answer |

## Kiosk and web pages

| File | Shows | Alt text |
|---|---|---|
| `kiosk.webp` | Kiosk by day | The kiosk: a clock and the orb, beside them tiles for the next train, to-dos, weather, shopping, lights, plugs and a timer |
| `kiosk-lights.webp` | Lights panel in the evening | The kiosk's lights panel: a drawn living room in the evening, every lamp in it lit, one button per lamp |
| `kiosk-night.webp` | Idle screen at night | The kiosk at night: a large clock in front of a night sky with constellations |
| `kiosk-small.webp` | 800x480 screen | The same kiosk on a 7 inch screen, with larger type and fewer words |
| `admin.webp` | Admin console | Admin console: two people, what each one's Jarvis is doing, today's cost, errors and jobs |
| `dashboard-dark.webp`, `dashboard-light.webp` | Dashboard, for GitHub's two themes | Web dashboard with Claude plan usage, running tasks and today's appointments |

## Videos

| File | Shows | Alt text |
|---|---|---|
| `ask.webp` | Question in the chat | Video: a typed question about when to leave, the answer appears, then a card with the route |
| `shopping.webp` | Shopping list from the chat | Video: typing Add milk to the shopping list, then the kitchen page with milk on the list |
| `workout.webp` | Ticking off sets | Video: ticking off two sets, a rest timer starts after each |
| `app-lamp.webp` | Lamps in the room picture | Video: tapping the lamps in the picture of the living room switches them off and on |
| `app-update.webp` | App update | Video: the app offers a new version, one tap on Update installs it |
| `kiosk-talk.webp` | Talking to the kiosk | Video of the kiosk: a finger holds the orb, the spoken question appears as text, then the answer |
| `kiosk-tiles.webp` | Tiles that open | Video of the kiosk: the lights tile grows into the room picture, lamps are switched, then the shopping list opens |
