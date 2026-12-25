# Platforms: macOS, Linux, Windows, Docker

The assistant is developed and run on macOS. The server itself (channels, app API, dashboard, routines and
almost every feature) is plain Python and runs anywhere; a handful of features are tied to macOS tools and
switch themselves off elsewhere. This page lists every dependency outside `uv sync`, what works where, how
to install on each OS, and how to move an existing Mac setup to another machine.

Status of each path, honestly:

| Path | Status |
|---|---|
| macOS (Apple Silicon) | The reference setup; everything works. |
| Docker (Linux container) | Image builds; a container with a throwaway config answers `/healthz` and stops cleanly. |
| Linux (Debian/Ubuntu) | The whole test suite passes on Linux (in a container, and in CI on Ubuntu). The systemd unit generator is unit-tested, not yet run on a real box. |
| Windows (native) | Code paths exist (file locks, signals, log folders) and are unit-tested with fakes, but nothing has run on Windows yet. Prefer Docker Desktop or WSL2 + the Linux path. |

`/doctor` has a **Platform** check: it names the OS, lists configured features that are inactive there, and
fails only when an enabled feature is missing a tool or package.

## Support matrix

| Feature | macOS | Linux | Windows | Docker |
|---|---|---|---|---|
| Discord channel, phone app API, dashboard/PWA, web push | yes | yes | yes¹ | yes |
| Master agent + sub-agents (Claude Agent SDK) | yes | yes | yes¹ | yes (agent folders must be mounted) |
| Routines, reminders, todos, board, doctor, usage | yes | yes | yes¹ | yes |
| Kitchen, transit, driving, weather warnings, football, portfolio, health (Zepp), calendar, location | yes | yes | yes¹ | yes |
| Philips Hue | yes (mDNS discovery via `dns-sd`) | yes (mDNS discovery via `avahi-browse` when installed; else set `smarthome.hue.host`, or Philips' cloud discovery) | yes¹ (set `smarthome.hue.host`, or cloud discovery) | yes (set `smarthome.hue.host`, or cloud discovery) |
| Voice memos (speech-to-text) | mlx-whisper on Apple Silicon; faster-whisper on Intel | faster-whisper (`--extra voice`) | faster-whisper (`--extra voice`)¹ | faster-whisper (in the image) |
| Spoken replies (Piper TTS) | yes | yes | yes¹ | yes |
| Spoken replies in the designed Qwen3 voice (`tts.engine: qwen3`) | Apple Silicon (`--extra voice-mlx`); Piper on Intel | Piper instead | Piper instead | Piper instead |
| Kiosk wake word "Hey Jarvis" (`kiosk.wake_word`, openWakeWord) | no | yes (`--extra wake`, `pw-record` or `parec`) | no | no |
| Mail listener (IMAP IDLE) | yes | yes | yes¹ | yes (`password_env`) |
| Mail password from the OS secret store | Keychain (`security`) | Secret Service/KWallet via `keyring` (`--extra secrets`) | Credential Manager via `keyring`¹ | no (use `password_env`) |
| `imap_via: system_python` (LibreSSL workaround) | yes | not needed (use `native`) | no | no |
| Run as a service | launchd | systemd user unit | Task Scheduler task (generated)¹ | `restart: unless-stopped` |
| `jarvis-instances` (several instances) | yes | yes | yes¹ | one container per instance |
| Tailscale watchdog (`connectivity`) | yes (starts the app, re-adds serve) | yes (checks, re-adds serve; cannot start `tailscaled`) | no | no (host or sidecar does it) |
| Debugger self-fixes + boot rollback | yes | yes (git checkout + systemd) | yes¹ (git checkout + a helper that restarts the task) | no (no git checkout in the image) |
| Spotify control (Web API) | yes | yes | yes¹ | yes |
| Spotify speaker chain (Bluetooth speakers, local player) | yes | yes, with `bluetoothctl` (fake-tested only, not yet run on a real box; the Spotify player must already run) | no | no |
| Library "Open on Mac" / "Show in Finder" buttons, Finder link | yes | no | no | no |
| Desktop window (`jarvis-desktop`, pywebview) | yes | untested (needs GTK or Qt WebKit) | untested (WebView2) | no |
| Menu-bar item, Dock icon, `Jarvis.app` bundle | yes | no | no | no |
| Android app build, screenshot tooling | yes | yes (paths differ) | yes (paths differ) | no |

¹ native Windows is untested, see the status table above.

## Dependency inventory

Everything the project uses that `uv sync` does not install. "Required" means the server won't be useful
without it; everything else only matters for the named feature.

### Runtime

| # | Dependency | Purpose / feature | Platforms | Elsewhere | Required |
|---|---|---|---|---|---|
| 1 | Python 3.12+ | runtime | all | uv downloads it | yes |
| 2 | uv | venv, lock file, all `uv run …` commands | all | `brew` / install script / `winget astral-sh.uv` | yes |
| 3 | git | clone/update, debugger worktrees, boot rollback, debug bundle revision | all | apt / winget `Git.Git` | yes (debugger: required; otherwise for updates) |
| 4 | Claude Code CLI | the Agent SDK drives it | all | bundled in the `claude-agent-sdk` wheel (per-OS binary); a `claude` on PATH is the fallback | yes |
| 5 | Claude login or API key | model access | all | see "Claude login" below | yes |
| 6 | ffmpeg | mlx-whisper audio decoding; Opus encoding of spoken replies (WAV without it); demo GIF | all | apt `ffmpeg` / winget `Gyan.FFmpeg` | optional (required for voice memos on Apple Silicon) |
| 7 | mlx-whisper | speech-to-text | Apple Silicon only | faster-whisper (`--extra voice`) | optional |
| 8 | faster-whisper (CTranslate2, PyAV) | speech-to-text off Apple Silicon; decodes audio itself | all | — | optional |
| 9 | Whisper model download | first voice memo downloads the model from Hugging Face (`~/.cache/huggingface`) | all | — | optional |
| 10 | Piper TTS (`piper-tts`, onnxruntime) | spoken replies | all | pip wheels for all three OSes | optional (`tts.enabled`) |
| 11 | Piper voice downloads | `.onnx` + `.onnx.json` per language into `data/tts/voices` on first use | all | copy the folder to skip the download | optional |
| 11a | mlx-audio (`--extra voice-mlx`) | Qwen3-TTS voice for spoken replies, run in a worker process | Apple Silicon only | Piper (automatic fallback), then the phone's own TTS | optional (`tts.engine: qwen3`) |
| 11b | Qwen3-TTS models + reference clips | Base + VoiceDesign models (~4 GB, `~/.cache/huggingface`) on first use or `/voice redesign`; designed reference clips in `data/tts/qwen3` | Apple Silicon only | copy both to skip the download/redesign | optional |
| 12 | `security` (Keychain CLI) | mail password (`mail_listener.password_keychain`) | macOS | `keyring` library (`--extra secrets`) or `password_env` | optional |
| 13 | `/usr/bin/python3` (system Python, LibreSSL) | IMAP bridge for servers that reject the venv's OpenSSL (`imap_via: system_python`) | macOS | not needed; use `imap_via: native` | optional |
| 14 | launchd / `launchctl` | service per instance, debugger restart | macOS | systemd user units (generated); Task Scheduler task on Windows (generated) | optional |
| 15 | Tailscale + its CLI | private HTTPS URL for the phone app/dashboard; connectivity watchdog | all (watchdog: macOS, Linux) | apt/winget; any reverse proxy with HTTPS also works | optional (needed for the phone app away from home) |
| 16 | Node.js (`node`, `npx`) | MCP servers of sub-agents that start with npx/node | all | apt / winget `OpenJS.NodeJS.LTS` | optional |
| 17 | `dns-sd` | Hue bridge mDNS discovery | macOS | Linux: `avahi-browse` (`apt install avahi-utils`); or set `smarthome.hue.host`; Philips' discovery service is the built-in fallback | optional |
| 18 | `blueutil` | connect Bluetooth speakers (`spotify.speakers`) | macOS | Linux: `bluetoothctl` (BlueZ, `apt install bluez`) | optional |
| 19 | `switchaudio-osx` | route the Mac's audio output to the speaker | macOS | Linux: `pactl` (PulseAudio or PipeWire's pulse server); without it the system's own choice is used | optional |
| 20 | `system_profiler` | read the Mac's Bluetooth address and audio devices | macOS | Linux: `bluetoothctl show` | optional |
| 21 | Spotify desktop app | local player for the speaker chain (`spotify.mac_player`) | macOS (started on demand); Linux (must already run and show up as a "Computer" device) | phone fallback (`spotify.fallback: phone`) | optional |
| 22 | `bleak` (`--extra speakers`) | BLE power-on for Ultimate Ears speakers | macOS, Linux (cross-platform library) | — | optional |
| 23 | `open` | "Open on Mac"/"Show in Finder" buttons; starting the Tailscale app | macOS | none (buttons hidden elsewhere) | optional |
| 24 | pywebview + pyobjc/AppKit (`--extra desktop`) | desktop window; menu-bar item and Dock icon (AppKit) | window: all (untested off macOS); menu bar: macOS | GTK/Qt (Linux), WebView2 (Windows) | optional |
| 25 | `osascript`, `iconutil` | `scripts/install_desktop_app.py`: build `Jarvis.app`, Desktop alias | macOS | none; use the dashboard PWA | optional |
| 26 | Fonts for the usage chart | Helvetica/SF/Arial, DejaVu Sans as fallback | all | apt `fonts-dejavu-core`; Pillow's built-in font otherwise | optional |
| 26a | `pdftoppm` (Poppler) | library thumbnails of PDFs without an embedded page image (scans work without it, via pypdf) | all (macOS falls back to QuickLook's `qlmanage`) | brew `poppler` / apt `poppler-utils`; not installed by the bootstrap scripts or the Docker image, such PDFs then show no thumbnail | optional |
| 26b | `age` | encrypts the off-machine backup copy (`backup.offsite`, docs/backup-offsite.md) | all | brew/apt `age`, winget `FiloSottile.age`; not in the bootstrap scripts or the Docker image; the doctor's Platform check reports it when missing | optional |
| 27 | Sub-agent folders and their own tools | each `agents.yaml` entry is a Claude Code project with its own dependencies (for example a job-hunt agent's fastembed/onnxruntime scripts) | per agent | install per agent folder; not part of this repo | optional |

### Development only

| # | Dependency | Purpose | Platforms | Elsewhere |
|---|---|---|---|---|
| 28 | Android SDK (platform 37) + JDK 17 | build `android/` (`./gradlew assembleDebug`) | all | Android Studio, or cmdline-tools + any JDK 17 |
| 29 | `adb`, Android emulator | install the app, screenshot runs | all | part of the Android SDK |
| 30 | Maestro | UI flows in `scripts/screenshots/` | macOS, Linux (Windows via WSL) | install script from maestro.dev |
| 31 | gifski, oxipng, pngquant, ImageMagick | demo GIF and PNG optimisation (skipped when missing) | all | apt / cargo / winget |
| 32 | Playwright + Chromium | dashboard screenshots (`uv run --with playwright …`) | all | same command |
| 33 | resvg-py, Pillow (via `uv run --with`) | `scripts/make_icons.py` (the `.icns` step needs `iconutil`, macOS) | all except `.icns` | same command |
| 34 | pytest, pytest-asyncio, ruff | tests and lint (`dev` group, installed by `uv sync`) | all | — |
| 35 | Docker | optional deployment path | all | Docker Desktop / Engine |

### Python extras

| Extra | Installs | When |
|---|---|---|
| *(none)* | the server; plus mlx-whisper automatically on Apple Silicon | always |
| `voice` | faster-whisper | voice memos on Linux, Windows, Intel Macs, Docker |
| `voice-mac` | mlx-whisper (already a default dependency on Apple Silicon) | explicit installs |
| `voice-mlx` | mlx-audio (Qwen3-TTS) | spoken replies in the designed voice on Apple Silicon (`tts.engine: qwen3`) |
| `secrets` | keyring | mail password from the OS secret store on Linux/Windows |
| `speakers` | bleak | Ultimate Ears power-on (speaker chain) |
| `desktop` | pywebview, Pillow | `jarvis-desktop` window |
| `dev` | pytest, pytest-asyncio, ruff | pip users; `uv sync` installs the equal `dev` group by default |

`uv sync --extra voice --extra secrets` combines them. `uv sync` removes extras that are not named;
`jarvis-instances update` works out the right set ([updating.md](updating.md)).

## Claude login

The Agent SDK does not talk to the API itself: it starts the Claude Code CLI as a subprocess and the CLI
authenticates. Which CLI: the binary bundled in the `claude-agent-sdk` wheel
(`.venv/lib/python3.12/site-packages/claude_agent_sdk/_bundled/claude`), else `claude` on `PATH`. The
subprocess inherits the assistant's environment and home folder, so the login must belong to **the same OS
user (same `$HOME`) that runs the assistant**.

The CLI looks for credentials in this order:

1. `ANTHROPIC_API_KEY` in the environment (the instance's `.env`): billed per token by the API. An empty value
   is removed by the assistant so it cannot shadow the login.
2. `CLAUDE_CODE_OAUTH_TOKEN` in the environment: a long-lived subscription token created with
   `claude setup-token` on any machine with a browser. The simplest option for headless boxes and containers.
3. The stored subscription login from `claude auth login` (or `/login` inside `claude`):
   - macOS: the login Keychain. It cannot be copied to another machine.
   - Linux and Windows: `~/.claude/.credentials.json` (mode 600). The CLI also keeps `~/.claude.json` and
     `~/.claude/` (settings, session transcripts under `projects/`) there.

`uv run jarvis-claude …` runs exactly the CLI the SDK will use (bundled first, else `PATH`), so
`uv run jarvis-claude auth login` signs in the right binary for the right user.

Check with `uv run jarvis-claude auth status`: `"authMethod": "claude.ai"` means the subscription login is active,
`"none"` means not signed in. Read Anthropic's current terms for using a subscription with Agent SDK apps.

## Install paths

### macOS

```sh
brew bundle                      # Brewfile: uv, git, ffmpeg + optional tools (edit it first if you want less)
uv sync                          # add --extra desktop / --extra speakers as needed
```

Then follow [setup.md](setup.md). Service: `python3 scripts/install_service.py` or `uv run jarvis-instances`.

### Linux (Debian/Ubuntu)

```sh
git clone https://github.com/<you>/personal_claude_assistant.git && cd personal_claude_assistant
scripts/bootstrap/linux.sh       # apt: git ffmpeg fonts; uv; uv sync --extra voice --extra secrets; config templates
                                 # options: --with-node --with-tailscale --no-voice
uv run jarvis-claude auth login  # prints a URL to visit and asks for the code; or set CLAUDE_CODE_OAUTH_TOKEN
uv run assistant -v
```

Service (systemd user unit, restarts on crashes, log in `~/.local/state/`):

```sh
python3 scripts/install_service.py          # classic single instance: personal-claude-assistant.service
uv run jarvis-instances new alice           # or one unit per instance: personal-claude-assistant-alice.service
loginctl enable-linger "$USER"              # keep user services running without an open session
systemctl --user status personal-claude-assistant-alice.service
```

Time zone: a fresh server or Raspberry Pi image is often on UTC. Reminders, briefings and the times in
answers follow the machine's clock, so set it once: `sudo timedatectl set-timezone Europe/Berlin` (your
zone). When `routines.timezone` is set and the machine is at another UTC offset, `/doctor` reports it under
"Platform".

Tailscale: `sudo tailscale up`, then `sudo tailscale set --operator=$USER` so the service user may run
`tailscale serve --bg 8787`; the connectivity watchdog finds `tailscale` on `PATH` or in `~/.local/bin`. Userspace-networking mode
(`tailscaled --tun=userspace-networking`, e.g. a Steam Deck or container) reports `Running` like any other and is not treated as down.

Mac-only parts on Linux (menu bar, Dock icon, opening/revealing files, Finder links) stay off and say "not available on this
platform"; the Doctor's Platform check lists them. Hue without `avahi-browse`: set `smarthome.hue.host` (cloud discovery is the fallback).
Mail password in the keyring: `uv run keyring set <service> <account>` (needs a running Secret Service such as
GNOME Keyring; on a headless box use `password_env` instead).

ARM boards (Raspberry Pi 4/5 and the like): use a **64-bit** OS with glibc (Raspberry Pi OS 64-bit, Debian or
Ubuntu arm64). The lock file has `aarch64` wheels for every compiled dependency, the same set as for Windows
and x86-64 Linux: the Agent SDK with its bundled Claude Code CLI, pydantic-core, cryptography, lxml, Pillow,
numpy, onnxruntime and Piper, and ctranslate2 + PyAV for `--extra voice`. A 32-bit OS (`armv7l`) or a musl
system (Alpine) has no wheel for onnxruntime (Piper needs it, and Piper is a default dependency) or
ctranslate2, and no SDK wheel with the bundled CLI, so `uv sync` cannot finish there. Read off the lock file;
not yet run on a Pi.

### Windows

Recommended: Docker Desktop (next section) or WSL2 with the Linux steps. Native, untested:

```powershell
git clone https://github.com/<you>/personal_claude_assistant.git; cd personal_claude_assistant
powershell -ExecutionPolicy Bypass -File scripts\bootstrap\windows.ps1    # winget: Git, FFmpeg, uv; uv sync; templates
uv run jarvis-claude auth login
uv run assistant -v
```

Service (a Task Scheduler task; generated, tested with fakes, not yet run on a real Windows machine):

```powershell
uv run python scripts\install_service.py     # classic single instance: task personal-claude-assistant
uv run jarvis-instances new alice            # or one task per instance: personal-claude-assistant-alice
schtasks /Query /TN personal-claude-assistant-alice
```

The task starts when you log on, runs as you in your session (no stored password, so the Claude login is
found), has no time limit and is restarted by the scheduler one minute after a failure. It runs the venv's
`pythonw.exe` (no console window); output goes to `%LOCALAPPDATA%\personal-claude-assistant[-<name>].log`, the
task definition is kept in `%LOCALAPPDATA%\personal-claude-assistant\`. Two differences from launchd and
systemd: stopping or restarting ends the process without a graceful shutdown (`schtasks /End`), and the
debugger restarts the assistant through a detached helper process (ending the task ends the assistant, so
it cannot run the task again itself). If the helper cannot start, the chat says so: restart with
`jarvis-instances restart <name>`.

By hand instead, with NSSM: `nssm install Jarvis C:\path\to\repo\.venv\Scripts\assistant.exe`, set
`AppDirectory` to the repo (or an instance folder plus `AppEnvironmentExtra JARVIS_HOME=<folder>`), and set the
service's log-on account to your user (`nssm set Jarvis ObjectName .\<user> <password>`).

### Docker

The image contains the server only: Python 3.12, uv, ffmpeg, git, the project with the `voice` extra, and the
Claude Code CLI from the SDK wheel. It runs as the unprivileged user `jarvis` (uid 1000).

```sh
cp docker.env.example docker.env            # container-level settings (optional values)
docker compose run --rm jarvis init         # creates ./jarvis-data/instances/main from the templates
$EDITOR jarvis-data/instances/main/.env jarvis-data/instances/main/config.yaml
docker compose run --rm jarvis login        # Claude subscription login, see below
docker compose up -d --build
docker compose ps                           # "healthy" once /healthz answers
docker compose run --rm jarvis pair         # QR code for the phone app
```

| What | Where |
|---|---|
| `/data` (bind mount `./jarvis-data`) | `JARVIS_ROOT`: `instances/<name>/{config.yaml,.env,agents.yaml,workspace/,data/}`, `instances.yaml`, `shared/` |
| `/home/jarvis` (named volume `jarvis-home`) | Claude login (`~/.claude/.credentials.json`, `~/.claude.json`), Whisper model cache, logs (`~/.local/state/`) |
| Port | `127.0.0.1:8787` on the host by default; inside the container the server binds `0.0.0.0` (`JARVIS_BIND_HOST`) |
| Health | `GET /healthz` (image `HEALTHCHECK` and compose `healthcheck`) |
| Instance | `JARVIS_INSTANCE` (default `main`), port `JARVIS_PORT`; one container per instance |

Commands of the entry point: `run` (default), `init`, `login`, `pair`, anything else is executed as is
(`docker compose exec jarvis claude auth status`, `docker compose exec jarvis jarvis-instances list`).

**Claude login in the container.** Three options, pick one:

1. `docker compose run --rm jarvis login` runs `claude auth login` inside the container: it prints a URL, you
   open it in any browser, sign in and paste the code back. The CLI writes `/home/jarvis/.claude/.credentials.json`;
   because `/home/jarvis` is a volume, the login survives rebuilds and restarts. Verify with
   `docker compose run --rm jarvis claude auth status`.
2. Put `CLAUDE_CODE_OAUTH_TOKEN=<token from "claude setup-token">` into `docker.env`.
3. Put `ANTHROPIC_API_KEY=…` into `docker.env` or the instance's `.env` (API billing).

Copying a Mac's login into the container is not possible (it lives in the Keychain).

**Does not work in Docker:** Bluetooth/BLE speakers and the Mac Spotify player, the desktop window and
menu-bar item, the Apple Keychain (use `password_env`), mlx-whisper (faster-whisper is used instead, on the
CPU), `imap_via: system_python`, launchd/systemd management, debugger self-fixes (no git checkout), the
Tailscale watchdog, Hue mDNS discovery (set `smarthome.hue.host`). Sub-agents work when their project folders are
mounted into the container at the paths named in `agents.yaml`; build with
`--build-arg INSTALL_NODE=true` when their MCP servers need Node. `--build-arg EXTRAS=""` drops speech-to-text.

**Phone access.** Easiest: run Tailscale on the Docker host and `tailscale serve --bg 8787`, then set
`dashboard.public_url` to that HTTPS URL. Optional sidecar instead: uncomment the `tailscale` service in
`docker-compose.yml`, add `network_mode: service:tailscale` to `jarvis` (and move `ports:` away), and create
`docker/tailscale/serve.json`:

```json
{
  "TCP": {"443": {"HTTPS": true}},
  "Web": {"${TS_CERT_DOMAIN}:443": {"Handlers": {"/": {"Proxy": "http://127.0.0.1:8787"}}}}
}
```

## Moving an existing Mac setup to a Linux box

1. **Stop the Mac instances** so the SQLite files are at rest: `uv run jarvis-instances stop all`
   (classic mode: `python3 scripts/install_service.py uninstall`).
2. **Copy the Jarvis root** (`~/Jarvis`: `instances/`, `instances.yaml`, `limits.yaml`, `shared/`) to the
   new machine, for example `rsync -a ~/Jarvis/ newbox:Jarvis/`. For Docker, copy it to `./jarvis-data/`.
   Classic mode: copy `config.yaml`, `.env`, `agents.yaml`, `workspace/` and `data/` from the repo instead.
   This carries memory, sessions, todos, kitchen, calendar and Spotify tokens, the dashboard token, web-push
   keys, downloaded Piper voices and the paired phones.
3. **Copy the sub-agent folders** named in each `agents.yaml` and install their own tools there.
4. **Install** on the new machine (Linux or Docker path above).
5. **Log Claude in again** on the new machine (`uv run jarvis-claude auth login` or `CLAUDE_CODE_OAUTH_TOKEN`): the Mac's
   login is in the Keychain and does not move. Optional: copy `~/.claude/projects/` and
   `~/.claude/plan-usage.json` if you want the old Claude Code usage history on the dashboard.
6. **Adjust each instance's `config.yaml`** (table below) and `agents.yaml` (folder paths:
   `/Users/<you>/…` becomes `/home/<you>/…`).
7. **Tailscale**: install it, `sudo tailscale up`, `sudo tailscale set --operator=$USER`,
   `tailscale serve --bg <port>` per instance. The new machine gets a new MagicDNS name, so update
   `dashboard.public_url`. To keep the old URL, remove the Mac from the tailnet and rename the new machine to
   the Mac's name in the Tailscale admin console.
8. **Start**: the launchd jobs stayed on the Mac. `uv run jarvis-instances start all` writes and starts the
   systemd units here (then `loginctl enable-linger "$USER"`); with Docker it is `docker compose up -d`.
9. **Phones**: pairing lives in `data/` and moves with it. If `dashboard.public_url` changed, pair again
   (`JARVIS_HOME=<instance folder> uv run app-pair`, scan the QR code) and run `uv run owntracks-setup` again
   for location sharing. If you kept the old URL, nothing to do.
10. **Check**: `/doctor` in chat. The Platform line shows what is inactive on the new OS.

What to change in `config.yaml`:

| Setting | On the Mac | On Linux / Docker |
|---|---|---|
| `logging.dir`, `doctor.log_files` | `~/Library/Logs/…` | delete the lines (per-OS default: `~/.local/state/…`) |
| `media.whisper_model` | an MLX model repo | ignored; set `media.faster_whisper_model` (`small`, `medium`, `large-v3-turbo`) and install `--extra voice` |
| `mail_listener.password_keychain` | Keychain item | store the same service/account with `keyring set` (`--extra secrets`), or switch to `password_env` (always in Docker) |
| `mail_listener.imap_via` | `system_python` | `native` |
| `connectivity.tailscale_cli` | `/Applications/Tailscale.app/…` | delete the line (found on `PATH`); in Docker set `connectivity.enabled: false` |
| `dashboard.public_url` | old tailnet URL | the new machine's URL |
| `dashboard.host` | `127.0.0.1` | unchanged; Docker overrides it with `JARVIS_BIND_HOST=0.0.0.0` |
| `spotify.speakers`, `spotify.mac_player` | Bluetooth speaker chain | Linux with Bluetooth: keep (pair the speakers again, see docs/spotify.md); otherwise remove, `spotify.fallback: phone` keeps the morning playlist |
| `library.finder_link`, `library.open_buttons` | Finder integration | remove |
| `smarthome.hue.host` | `null` (mDNS) | the bridge's IP |
| `debugger.enabled` | optional | Linux: works with a git checkout; Docker: `false` |
| `agents.yaml` paths | `/Users/…` | new paths; in Docker the container paths of the mounted folders |

## What changed in the code for portability

- `util/osinfo.py`: OS name, Apple Silicon, container detection, per-OS log folder.
- `util/filelock.py`: `fcntl.flock` on macOS/Linux, `msvcrt.locking` on Windows (single-instance guard, run
  slots, nightly debugger lock).
- `instances/service.py`: `make_service()` returns launchd (`launchd.py`), systemd (`systemd.py`), Task
  Scheduler (`taskscheduler.py`) or, on any other OS, a stand-in that explains what to do. `jarvis-instances`
  and `scripts/install_service.py` use it.
- `media/transcribe.py`: `media.stt_backend` (`auto` | `mlx` | `faster-whisper`).
- `mail_listener/imap.py`: `password_keychain` goes through `keyring` off macOS.
- `connectivity/tailscale.py`: the watchdog also runs on Linux.
- `debugger/service.py`: restart through `systemctl --user` on Linux, through a detached helper
  (`TaskSchedulerService.restart`) on Windows.
- `security/scan.py`: the nightly scan skips its file-mode checks (world-writable, secret file readable by
  others, executable) on Windows, where access rules live in ACLs and every file reports mode 666; the
  content and repo-leak scans run everywhere.
- `instances/share.py`: `jarvis-instances share ideas` links each member's `ideas.md` to the shared file; it
  checks that symlinks can be created (on Windows: Developer Mode or administrator) before it moves anything.
- `util/console.py`: the command-line tools (`assistant`, `jarvis-instances`, `app-pair`, `owntracks-setup`,
  `calendar-auth`) write a character the output cannot encode as a `\uXXXX` escape instead of failing; this
  matters on Windows when output goes to a file or a pipe (ANSI code page: no check mark, arrow or QR block).
- `doctor/platform.py`: the Platform check.

## Backup and smoke test

The `backup` feature (default on, `backup:` in `config.yaml`) is the same on every platform: nightly at
`backup.time` (03:00) it copies every `*.db` of the instance's data folder (and the shared folder when present)
with the sqlite3 backup API, plus small JSON/YAML state files. Secret-looking files are skipped. Target:
`<jarvis root>/backups/<instance>/` (`backup.dir` overrides; folders 0700, files 0600); 7 daily and 4 weekly
copies are kept. Once a month a restore test opens the copies; `/backup` (admin) shows the status, `/backup now`
runs it and the restore test. The doctor has a "Backup: last success" check. The copy is local unless
`backup.offsite` is set ([backup-offsite.md](backup-offsite.md)): that needs the `age` binary (brew/apt `age`,
winget `FiloSottile.age`); its `*_keychain` settings read the macOS Keychain, elsewhere `keyring`
(`--extra secrets`).

A backup missed because the server was off runs about 3 minutes after the next start, once; instances on one
machine take turns. After a sleep it runs within 5 minutes. The other nightly jobs after an outage:

| Job | Made up for? |
|---|---|
| Backup, security check (10 min after the start, covers the files since the last one), memory upkeep (after 10 min) | yes |
| Update canary, doctor | yes, later on the same day (as before) |
| Briefing, evening and weekly review, your own routines | only up to 2 hours late: a later one would be stale |
| Lidl sync | no: the next night fetches the same receipts |
| Night shift, nightly debugger, weekly regression | no: they would use the plan while you are using it |

Two quiet checks run beside it: a smoke test 20 s after start (state db, `/healthz`, the public Tailscale URL
when configured, the agent object; it posts only on failure) and a disk watch (alert below `backup.disk_min_gb`,
at most every 12 h). Failures go to the admin as system notices.

## Follow-ups (not done)

- Bluetooth speaker chain on Linux: the `bluetoothctl` + `pactl` path exists and is tested with fakes; run it
  on a real box, and decide how a headless player (librespot/spotifyd, which shows up as "Speaker", not
  "Computer") is picked.
- Windows: a real test run, including the generated Task Scheduler task (`instances/taskscheduler.py`: XML
  import, state query through PowerShell, `pythonw.exe` with output sent to the log, and the
  detached helpers that restart the task: do they get out of the task's job?). Still missing there: a
  graceful stop.
- Run the Linux path on a real box (systemd user unit, Tailscale operator mode, keyring on a desktop session).
- Desktop window on Linux/Windows (pywebview backends) and a tray icon replacing the macOS menu-bar item.
- Hue mDNS discovery on Windows (`zeroconf`), currently `smarthome.hue.host` or cloud discovery. Linux uses
  `avahi-browse` (tested with fakes; not yet run against a real bridge).
- CI: the suite already runs on Ubuntu for every push and pull request (`.github/workflows/ci.yml`). Still
  missing: a job that builds the Docker image, and a Windows runner for the suite.

## Running on Linux (systemd)

`jarvis-instances new|start|stop|restart|status <name>` and `python3 scripts/install_service.py` write a
user unit to `~/.config/systemd/user/personal-claude-assistant[-<name>].service`, run `systemctl --user
daemon-reload`, then enable and start it. The unit is `Type=notify` with `WatchdogSec=120`: the app sends
`READY=1` and watchdog pings itself (`util/sdnotify.py`, stdlib), and `Restart=on-failure` restarts crashes
and hangs. Output goes to the instance log file (`~/.local/state/`); `SyslogIdentifier` is set for tools that
read the journal. On a headless box (Steam Deck, Raspberry Pi) run `loginctl enable-linger "$USER"` once,
or the units stop at logout; the doctor platform check notes when linger is off or a unit is not enabled.
