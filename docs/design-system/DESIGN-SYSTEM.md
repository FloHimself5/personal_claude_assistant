# Jarvis design system

Status: **confirmed** for the kiosk (approved 2026-12-25); the phone app has its basics, icons and orb, sections follow. Values live in
`tokens.json`; `tokens.css` is generated (`uv run python scripts/design_tokens.py write`, `check` verifies sync, `contrast`
prints every pair). The kiosk's `style.css` repeats the colours; a test keeps them equal. Live samples: `styleguide.html`.
Android/admin mapping: `MAPPING.md`.

## Principles

- **Quiet surfaces.** Page, tile, raised control: three neutral steps. No outlines, no gradients, no glow outside the orb.
- **Colour has a job.** Blue is Jarvis (orb, Talk, focus, running timer). Amber is "on" or "needs you". Red is an error. The
  selected choice is filled with the text colour. Everything else is neutral.
- **Size follows content.** What matters today is wide, a switch or a timer is small. No half-empty boxes.
- **One of each.** One font, one icon set (24 px line icons, 1.75 stroke, round ends), one clock. No emoji as icons.
- **Glanceable.** One fact per tile, readable from 1-2 m; larger screens get larger type.
- **Nothing cut off.** Text ends at a word, a list ends with "3 more", empty states are a short sentence.
- **Touch-first.** Targets of at least 56 px, no hover states, press = "sink" (scale .94 and darken).
- **Local and private.** The font is served by the kiosk itself (Manrope, SIL Open Font License); no external requests.
- **Night.** After sunset the same layout in darker values and with less motion; after inactivity a quiet clock scene.

## Layout

- **Board.** Stage (500 parts) and tiles (660 parts), 48 px apart, 32 px page edge. Clock and date above the orb, buttons above
  the tiles. Compact at max-width 1100 px or max-height 700 px, small at 860 px or 620 px (800 x 480:
  fewer words, 48 px targets 8 px apart, nothing below 16 px; docs/kiosk.md "Small screens"), large from 1700 x 950.
- **Tiles.** Six columns, 12 px gap; places are wide (6), half (3) or small (2). 20 px radius, 20/24 px padding: a label with its
  icon, one figure, one or two muted lines at the bottom.
- **Panel.** A tile grows in place into its panel (24 px radius, `elevation.panel`, 420 ms in, 300 ms out; at night only a
  fade). Title or view switch on the left, one 64 px close button on the right.
- **Drag-rearrange.** Long-press enters edit mode: tiles wiggle (at night a dashed outline), the lifted tile scales 1.04 with
  `elevation.lift`, others glide (FLIP, 240 ms). A "Done" button ends it.

## Components

| Component | Rules |
|---|---|
| Tile | label 19 px muted + icon 23 px, figure 60 px (32 px small), lines 22 px (18 px small); `:active` scale .97 |
| Tile icon | muted; amber when something in the tile is on |
| Button | 56 px min, 16 px radius, `bg2` fill (`bg3` on a row), weight 600, focus ring 3 px accent offset 2 px |
| Primary / selected | `text` fill, `bg0` text (Send, Done, selected view, selected setting) |
| Talk button | 76 px high, 20 px radius, accent fill, microphone icon, 24 px; held = `rec` colour and the running time |
| Orb | see below; press and hold to talk |
| Jarvis's line | 26 px, centred under the orb, at most 5 lines, then it scrolls and fades |
| I heard block | `bg1`, 16 px radius, 5 s; failure = `bad` text |
| Status pill | only when something is wrong |
| Banner | over the orb, never over a control; error `banner-bad`, info `banner-info`, ringing = `warn` fill |
| Row | 72 px min, 16 px radius, `bg2`; `.done` = 55 % opacity and strike |
| Level bar | dark track, amber highlight slides to the level; "Off" is neutral |
| Room switch | 84 px, name and state; amber when on, dashed when not reachable |
| Room picture | base picture plus one layer of light per lamp, 500 ms fade |
| Keyboard | 40 vh (48 vh compact, 236 px small); keys 44 px min, 12 px radius, special keys on `bg3`, Send in `text` fill |
| QR overlay | white square (min(64vh, 500px)), 18 px radius; always the only focus |

### Orb states

Names equal the Android `OrbState`: idle, listening, recording, cancel, thinking, speaking, tools, needs_you, offline.
Hues: accent at rest, violet joins while thinking, red while recording, amber for needs_you, grey offline. One dot orbits at
rest, three while thinking, one per running helper. The kiosk draws it with WebGL (`orbgl.js`), the app with the same shader in
AGSL (`ui/OrbShader.kt`); fallback on both is the canvas orb
(`ui/Orb.kt`, ported to `orb.js`).

## Motion rules

1. Animate only transform and opacity. 2. Default easing `motion.ease`; durations 140 ms (press) to 420 ms (panel).
3. One thing moves at a time. 4. Night: no repeating animation except the orb and the slow idle drift (360 s), ringing waves twice.
5. `prefers-reduced-motion`: no drift, no transitions on the idle scene. 6. Press feedback is instant and reversible.

## Accessibility

- Minimum touch target 56 px (keys 44 px, accepted because keys are dense and 1 m away is not the use case there).
- Focus ring: 3 px accent, 2 px offset, on every button and input. Icon-only buttons have a label.
- State is never colour-only: switches say On / Off / not reachable, the ringing banner also pulses and shows text.
- Contrast: every pair in `scripts/design_tokens.py` passes by day and by night (4.5 for text, 3 for icons and focus), checked by a
  test. Lowest: muted on bg3, 4.7. Not covered: the idle scene text and the red recording button.

## Copy tone (DE/EN)

Short, calm, first person for the assistant, no exclamation marks, no blame. State what happened and what happens next.
EN: "Timer started, ten minutes." / "I could not reach the server. I will keep trying." DE: "Timer gestellt, zehn Minuten." /
"Ich erreiche den Server nicht. Ich versuche es weiter." Labels are nouns ("Wetter", "Weather"); buttons are verbs
("Fertig", "Done"). Numbers and times use the user's locale; German uses "du".
