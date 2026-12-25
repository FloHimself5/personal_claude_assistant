# Token mapping

Status: the kiosk tokens are confirmed (2026-12-25); this mapping still describes the older kiosk values in places and is the
to-do list for the app and the admin console. Sources: Android `ui/Theme.kt` + `ui/Palettes.kt` ("Jarvis Core", Material 3,
accent hue chosen per instance, light and dark), admin console `admin_console/templates/_style.css` (macOS-like, light + dark by
`prefers-color-scheme`, accent from the system).

## Colour

| Kiosk token | Android (Jarvis / M3) | Admin CSS | Gap |
|---|---|---|---|
| bg0 `#07090d` | `BgBottom` / `background` (dark: hsl(h,.55,.10ish)) | `--bg` `#1e1f22` | admin much lighter, flat grey not tinted |
| bg1 | `Panel` / `surfaceContainer` | `--group` `#232528` | similar role |
| bg2 | `SurfaceHigh` | `--surface` `#2a2c30` | admin has no gradient |
| bg3 | `Border`/`outlineVariant` (accent alpha) | `--line` `#3a3d43` | Android border is accent-tinted alpha, kiosk opaque |
| text | `Text` / `onBackground` | `--fg` | close |
| muted | `TextMuted` / `onSurfaceVariant` | `--muted` | close |
| accent | `Accent` / `primary`, computed per hue | `--acc` (system) | kiosk fixed hue 197; Android already generalises, so kiosk accent = Android BLUE-ish default |
| accent-dim | `primaryContainer` | `--acc-s` | admin uses alpha mix |
| on-accent | `OnAccent` | none (white) | admin lacks token |
| ok | `Ok` `#5BE3A1` (identical) | `--ok` `#4fc585` | admin slightly darker |
| warn | `Warn` `#FFC857` (identical) | `--warn` `#e4ab52` | close |
| bad | `Error` `#FF9AAA` | `--bad` `#f2766b` | kiosk is a different red; align to one |
| rec | none (OrbState recording) | none | add |
| banner-* | `errorContainer`, none for warn/info | `--bad-s`, `--warn-s`, `--acc-s` | admin has the soft tokens; Android lacks warn/info containers |
| night variants | none (Android has light/dark, not day/night) | none | proposal only |

## Type

Kiosk: system-ui, 24 px base. Android: Manrope (display) + Inter (body) + JetBrains Mono (labels), M3 scale (bodyLarge 16 sp
etc.). Admin: system UI stack, mono stack. Gap: the kiosk is read at 1-2 m so its sizes (18-48 px) are not transferable to the
phone; transfer **roles** (caption, label, title, key, talk), not sizes. The kiosk now uses Manrope too, from its own server.

## Radius and shape

| Kiosk | Android `Shapes` | Admin |
|---|---|---|
| key 12 | small 12dp | `--r` 8 / `--r-l` 12 |
| input/button 16 | medium 16dp / `Jarvis.Card` | `--r-l` 12 |
| row/heard 20 | large 20dp | none |
| tile 28 | extraLarge 28dp | none |
| panel 30 | none (nearest 28) | none |
| pill 99 | `Jarvis.Pill` | none (add) |

Radii already line up with Android (12/16/20/28). Admin is tighter by design (desktop density).

## Spacing, size, elevation, motion

- Spacing: kiosk 4-24 px; Android uses ad-hoc dp (no token object); admin has `--gap` 14, `--pad` 20, `--row` 34. Gap: Android needs a spacing scale; admin rows are dense and should stay.
- Touch size 56 px vs. Android 48 dp (M3 minimum): fine on phone; admin is pointer-driven, no target.
- Elevation: kiosk uses black shadows (3 levels + glow); Android `glass()` modifier uses borders/blur instead; admin has one `--shadow`. Gap: no shared elevation tokens.
- Motion: kiosk easing `cubic-bezier(.2,.8,.2,1)`; Android honours `LocalReducedMotion`; admin has none. Gap: motion tokens and reduced-motion rule are missing on both.
- Orb: names identical to Android `OrbState` (kiosk is the port); no mapping needed.

## Ten highest-value adoption steps (ranked)

1. **Android: one `JarvisTokens` source** generated from `tokens.json` (colours, radii, spacing) so the three surfaces cannot drift.
2. **Align semantic colours** ok/warn/bad (Android error `#FF9AAA`, kiosk `#FF8F8F`, admin `#f2766b`) to one set with day/night values.
3. **Android: add warn and info container colours** (`banner-warn`, `banner-info`) next to the existing `errorContainer`.
4. **Admin: add `--rec`, `--on-accent`, `--r-pill`** and use the pill for chips and badges.
5. **Shared spacing scale** (4/6/10/12/16/18/22/24) as Android `Dimens` and admin `--space-*`.
6. **Shared motion tokens** (ease, press 140 ms, panel 420 ms) and honour reduced motion in admin (it has no rule).
7. **Day/night for the phone**: map the kiosk night proposal to the app's dark scheme with calmer motion when the system is in night/battery-saver (needs user decision).
8. **Switch and chip components** defined once (kiosk has no switch; app and admin do), then back-ported to the kiosk.
9. **Focus ring rule** (3 px accent, 2 px offset) in admin and Compose `Modifier.focusable` styling.
10. **Contrast gate in CI**: run `scripts/design_tokens.py contrast` as a test (already covered for main text) and extend the pair list to Android and admin palettes.
