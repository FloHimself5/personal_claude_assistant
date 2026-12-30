# Third-party parts

The project's own code is AGPL-3.0-only ([LICENSE](LICENSE)). These parts have licences of their own. Python and Android
packages are installed by uv and Gradle and carry their licences themselves; `uv.lock` and
`android/gradle/libs.versions.toml` list them.

## In this repository

| Part | Where | Licence |
|---|---|---|
| Manrope (font) | app, kiosk | SIL Open Font License 1.1 ([text](src/personal_claude_assistant/kiosk/web/manrope-OFL.txt)) |
| JetBrains Mono (font) | app | SIL Open Font License 1.1 ([text](android/OFL-JetBrainsMono.txt)) |
| htmx 2 and its SSE extension | dashboard | Zero-Clause BSD |

## Downloaded when you switch a feature on

Not part of the repository. Read the licence of a model before you use it, above all commercially.

| Part | For | Licence |
|---|---|---|
| openWakeWord's `hey_jarvis` model | "Hey Jarvis" on the kiosk | CC BY-NC-SA 4.0: **not for commercial use** ([docs/kiosk.md](docs/kiosk.md#wake-word-hey-jarvis)) |
| Whisper models | speech to text | MIT (OpenAI); see the page of the converted model |
| Piper voices | spoken replies | differs per voice, see its model card |
| Qwen3-TTS models | spoken replies on Apple Silicon | see the model's page |

## Services and data

Open Food Facts, OpenStreetMap (Nominatim, map tiles), OSRM, Open-Meteo, Bright Sky (DWD), OpenLigaDB, TVmaze and
transport.rest have their own terms and ask for fair use. Which one is asked for what:
[docs/data-flows.md](docs/data-flows.md).
