# Jarvis design system (DRAFT)

Status: **draft, provisional.** Extracted from the Bento kiosk page (`src/personal_claude_assistant/kiosk/web/`)
before the user has confirmed that layout. Values live in `tokens.json`; `tokens.css` is generated
(`uv run python scripts/design_tokens.py write`, `check` verifies sync). Live samples: `styleguide.html`.
Android/admin mapping: `MAPPING.md`.

## Principles

- **Calm.** Dark Fjord palette, one accent hue, motion only on transform/opacity, nothing repeats without a reason.
- **Glanceable.** Big type (24 px base, 26 px titles), one fact per tile, readable from 1-2 m.
- **Touch-first.** Targets of at least 56 px, no hover states, press = "sink" (scale .94 and darken).
- **Idle by sun.** After inactivity the page becomes a quiet clock scene; sunrise/sunset decide day vs. night.
  Night calms further: no repeating pulses, panels only fade, slower drift.
- **Local and private.** No web fonts, no external requests, no icons from CDNs.

## Layout

- **Bento grid.** Board = two columns (5fr stage with orb, 6fr tile side). Tiles: 2 equal columns, equal rows,
  16 px gap. Compact layout at max-width 1100 px or max-height 700 px, stacked at max-width 860 px.
- **Tile anatomy.** 28 px radius, 18/22 px padding, 2 px `bg3` border, gradient `bg2` to `bg1` (160 deg), 6 px inner gap:
  small muted label, one big value, one muted detail line. Text never overflows (`min-width: 0`, ellipsis).
- **Panel/overlay.** A tile grows in place into its panel (drawer, 30 px radius, `elevation.panel`, 420 ms in, 300 ms out;
  at night only a fade). One close button (min 150 x 64 px) in the top bar. Overlays (QR, keyboard) cover the stage, not the page.
- **Drag-rearrange.** Long-press enters edit mode: tiles wiggle (360 ms, day only; at night a dashed accent outline).
  The lifted tile scales 1.04 with `elevation.lift` and follows the finger; others glide to the new slot (FLIP, 240 ms).
  A "Done" pill ends it.

## Components

| Component | Rules |
|---|---|
| Tile | see anatomy; `:active` scale .97 |
| Panel | grown tile, `bg1` fill, accent-tinted border |
| Button | 56 px min, 16 px radius, 2 px `bg3` border, `bg2` fill, focus ring 3 px accent offset 2 px |
| Talk button | 88 px high, pill, accent fill, `on-accent` text, 34 px bold, glow; held = `rec` colour |
| Orb | canvas, left stage, press-and-hold to talk; state label below (22 px muted) |
| I heard block | `bg1`, 20 px radius; label muted, text normal; fades after 5 s; failure/silent/send-fail = `bad` border and text |
| Say line | 4 px accent left rule, 16 px indent, scrolls past 5.4 em |
| Keyboard | on-screen, 40 vh (46 vh compact); keys 44 px min, 12 px radius, 28 px text, special keys on `bg3`; pressed = scale .94 |
| Settings/list row | 72 px min, 20 px radius, `bg2`; `.on` = accent border + info fill; `.done` = 55 % opacity and strike |
| Switch | not in the kiosk today (proposed, see styleguide): 72 x 40 pill, accent when on |
| Chip/pill | 99 px radius, 2 px border, 20 px; `ok` / `bad` variants colour text and border |
| QR overlay | white square (min(64vh, 500px)), 18 px radius, caption below; always the only focus |
| Toast/banner | 16 px radius, `elevation.banner`, drop-in 300 ms; error = `banner-bad`, ringing = `banner-warn` + pulse, toast = `banner-info` |

### Orb states

Names equal the Android `OrbState`: idle, listening, recording, cancel, thinking, speaking, tools, needs_you, offline.
Kiosk page states map: listening to recording (held orb), alert to needs_you, error/offline to offline.
Colours come from the accent hue (core lightness 84/44/16, glow 62, rim 80 in dark), `dim` lowers lightness by 6.
`orb.js` is a port of `ui/Orb*.kt`: change both together.

## Motion rules

1. Animate only transform and opacity. 2. Default easing `motion.ease`; durations 140 ms (press) to 420 ms (panel).
3. One thing moves at a time. 4. Night: no repeating animation except slow idle drift (360 s), ringing waves twice.
5. `prefers-reduced-motion`: no drift, no transitions on the idle scene. 6. Press feedback is instant and reversible.

## Accessibility

- Minimum touch target 56 px (keys 44 px, accepted because keys are dense and 1 m away is not the use case there).
- Focus ring: 3 px accent, 2 px offset, on every button and input.
- State is never colour-only: error blocks also change text, ringing banner also pulses and shows text.
- Contrast (WCAG 2.x, computed by `scripts/design_tokens.py contrast`, day / night). Needs 4.5 for text, 3 for UI:

| Pair | Day | Night |
|---|---|---|
| text on bg0 | 17.04 | 13.81 |
| text on bg1 | 15.34 | 12.93 |
| text on bg2 | 13.53 | 11.94 |
| muted on bg0 | 9.36 | 7.50 |
| muted on bg1 | 8.43 | 7.02 |
| muted on bg2 | 7.43 | 6.48 |
| muted on bg3 | 5.63 | 5.27 |
| accent on bg0 / bg2 | 9.04 / 7.18 | 6.44 / 5.56 |
| on-accent on accent | 7.48 | 5.26 |
| ok / warn / bad on bg0 | 12.28 / 12.95 / 9.09 | 8.85 / 9.34 / 6.74 |
| bad on banner-bad | 6.89 | 5.52 |
| text on banner bad / warn / info | 12.91 / 10.80 / 11.47 | 11.32 / 9.89 / 10.34 |

No failures among these pairs. Not covered: the idle scene text (ember date on a black sky) and the recording button text
(`#2a0007` on `rec`), both visually fine but unmeasured; the white-on-dark QR needs no check.

## Copy tone (DE/EN)

Short, calm, first person for the assistant, no exclamation marks, no blame. State what happened and what happens next.
EN: "Timer started, ten minutes." / "I could not reach the server. I will keep trying." DE: "Timer gestellt, zehn Minuten." /
"Ich erreiche den Server nicht. Ich versuche es weiter." Labels are nouns ("Wetter", "Weather"); buttons are verbs
("Fertig", "Done"). Numbers and times use the user's locale; German uses "du".
