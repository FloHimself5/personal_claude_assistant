# Token mapping

Status: the kiosk tokens are confirmed (2026-12-25). **The phone app uses them since the step after 0.8.13** (basics, icons, always
dark, orb); single sections get their own design pass later. The admin console is still to do. Sources: Android `ui/Palettes.kt`
(values) + `ui/Theme.kt` (type, shapes, card, pill) + `ui/kit/` (controls, icons); admin `admin_console/templates/_style.css`.

## Colour

`LookTest` compares the app's blue palette with `tokens.json`, by day and by night.

| Kiosk token | Android (Jarvis / M3) | Admin CSS (gap) |
|---|---|---|
| bg0 | `BgBottom` / `background` | `--bg` `#1e1f22` (much lighter, flat grey) |
| bg1 | `Panel`, `step(0)` / `surface`, `surfaceContainer` | `--group` `#232528` |
| bg2 | `Surface`, `step(1)` / `surfaceContainerHigh` | `--surface` `#2a2c30` |
| bg3 | `SurfaceStrong`, `BorderSoft` (tracks, never outlines), `step(2)` | `--line` `#3a3d43` |
| text, muted | `Text`, `TextMuted` | `--fg`, `--muted` (close) |
| accent, on-accent | `Accent`, `OnAccent` / `primary` | `--acc` from the system, no on-accent |
| accent-dim | `AccentDim` / `primaryContainer` (the small action, `Pill(strong)`) | `--acc-s` |
| on, on-on | `On`, `OnOn` (switches, levels, active scene) | none |
| ok, warn, bad | `Ok`, `Warn`, `Error` | `--ok`, `--warn`, `--bad` (other values) |
| rec | none: the orb's recording colour and `Error` | none |
| banner-* | `errorContainer`, `warnContainer`, `infoContainer` | `--bad-s`, `--warn-s`, `--acc-s` |
| night values | `LookSetting.calm`: 22:00 to 06:00 on the dark look | none |

Differences on purpose: the accent follows the instance's colour (Blue = the kiosk's values; the other hues get the same weight on
the same neutral surfaces). Amber never fills a card on the phone, it turns brown there; it stays in words, icons and switches.
Look = "Always dark" (default) or "Follow the phone"; the light colours are the app's own, no kiosk tokens.

## Type

Manrope everywhere: 500 for running text, 600 for titles, figures and labels (static files, `android/FONTS.txt`). JetBrains Mono
only for logs. Material 3's phone sizes; roles are transferred, not the kiosk's sizes (read at 1-2 m). The small label is 13 sp, no
capitals (`Jarvis.Label`, `MonoLabel`).

## Radius and shape

| Kiosk | Android | Admin |
|---|---|---|
| key 12 | `Chip` (pills, chips, segments) | `--r` 8 / `--r-l` 12 |
| input, button, row 16 | `Control` | `--r-l` 12 |
| tile 20 | `Card` | none |
| panel 24 | `PanelShape` (sheets, dialogs, front page panel) | none |
| pill 99 | `Pill`, only small badges | none (add) |

## Surfaces and controls (Android)

- No outlines. A surface lies one step above what is below it: `LocalStep` counts, `GlassCard`, `Modifier.glass()` and the controls
  read it. Focus ring of a field: 2 dp accent, red when the value is wrong.
- Screens import `Button`, `TonalButton`, `Switch`, `TextField`, `AlertDialog`, `ModalBottomSheet`, `FullScreenDialog` ... from
  `ui/kit/Controls.kt`, never from `androidx.compose.material3` (`LookTest`).
- `Button` = the one action (accent). `Pill(strong)` = small action (accent-dim). `selected` = filled with the text colour. `on` = amber.
- Icons: `ui/kit/LineIcons.kt`, 24 px, 1.75 stroke, round ends; the kiosk's own paths where it has the icon. No emoji as icons;
  emoji in people's content and in messages stay.
- Touch 48 dp for main controls (kiosk 56 px); small pills are 40 dp high.
- Spacing is still ad hoc (4/8/12/16 dp); page margin 16 dp.

## Orb

States equal `OrbState`. `ui/OrbShader.kt` is `kiosk/web/orbgl.js` in AGSL (Android 13+): change both together. Its inputs come from
`OrbMorph` (`OrbUniforms`), so states and timing have one source; `OrbLogic.inner` and `OrbLogic.flow` equal `hues` and `flow` in
orbgl.js. The canvas orb (`ui/Orb.kt`, mirrored by `orb.js`) draws below Android 13, in the light look, with "remove animations", in
battery saver, below 60 dp, and once the shader failed or was too slow at half resolution. 30 pictures a second at rest, 60 otherwise,
none while off screen.

## Next steps

1. **Sections one by one** (app): Post, Money, Us, Training and Learn still have their old layout in the new clothes.
2. **Admin**: take over the colours, `--rec`, `--on-accent`, `--r-pill`, the 20/24 radii and one spacing scale.
3. **Spacing scale** as Android `Dimens` and admin `--space-*`.
4. **Generate** the Android palette from `tokens.json` instead of comparing it in a test.
5. **Home screen widgets**: Board, Needs you and Scan have the new surfaces and icons (`widget/WidgetSurfaces.kt`); the others only take the colours.
