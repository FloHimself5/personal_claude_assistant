# Running Jarvis on a Steam Deck (always-on home server)

A step-by-step guide to move Jarvis from a Mac to a Steam Deck that stays plugged in and runs the server.
The laptop stays the workshop (code, app builds, phone installs); the Deck becomes production.
Status: written 2026-12 from the repo's own docs and public sources. **Nothing here has been run on a real Deck yet**,
so steps marked ⚠ are the ones to watch. Tell Claude when one behaves differently and we fix the guide.

Placeholders: `<deck>` = the Deck's name or IP, `<name>` = an instance name, `<repo-url>` = the Git remote of this repo,
`<tailnet-name>` = the Deck's Tailscale name.

Related: `docs/migration.md` (the pack/unpack tool), `docs/platforms.md` ("Running on Linux (systemd)"),
`docs/monitoring.md` ("Jarvis is down" watchdog), `docs/instances.md`.

## 0. The plan in one picture

1. Prepare the Deck (always on, SSH, tools, Tailscale). *Phase A, about 1 hour, nothing touches the Mac.*
2. Install Jarvis on the Deck and **rehearse** with a copy of an instance. *Phase B, the Mac keeps serving the phones.*
3. Run a week in parallel (the Deck copy gets no phone traffic). *Phase C.*
4. **Cutover**: stop the Mac instance, final pack, apply on the Deck, start, switch the phones. *Phase D.*
5. Keep the Mac copy untouched for 7 days as the rollback. *Phase E.*

Rule that prevents the worst failure: **only one server is live for the phones at a time.**

## Phase A: prepare the Deck

### A1. Always on
- [ ] Keep the charger plugged in.
- [ ] Turn off suspend: in Desktop mode open Settings > Power Management, and for "On AC Power" untick suspend
  (community reports say the Gaming-mode sleep setting alone is not enough; verify by leaving it idle for 30 minutes
  with the screen off). The display may turn off, the system must stay awake.
  Note: newer SteamOS versions have a low-power "screen off" download mode and still go to sleep below about 20 %
  battery when on battery ([GamingOnLinux](https://www.gamingonlinux.com/2025/11/steam-deck-gets-a-new-low-power-screen-off-downloads-mode)),
  so keep it on AC.
- [ ] Battery charge limit: I could not confirm an official setting in current SteamOS, so check Settings > Battery in
  your version. If there is none, plan for the Deck to sit at 100 % on AC (⚠ battery wear is the trade-off; the Pi
  replaces the Deck later).
- [ ] Note your SteamOS version and `df -h /home` (free space).

### A2. Switch to Desktop mode, set a password, enable SSH
In Desktop mode open Konsole:
```
passwd                                   # sets the password of the "deck" user (needed for sudo)
sudo systemctl enable --now sshd         # start SSH now and at every boot
```
From the laptop on the same Wi-Fi:
```
ssh deck@<deck>                          # Deck name or IP (ip a shows it)
```
Then add your laptop key so you do not type the password: `ssh-copy-id deck@<deck>`.
Sources: [pimylifeup](https://pimylifeup.com/steam-deck-ssh/), [guide](https://mducharm.github.io/guides/steam-deck-ssh-setup.html).
⚠ A SteamOS update can reset system tweaks; enabled services live in `/etc`, which normally survives, but re-check SSH
after the first big update.

### A3. Tools, all in /home (no system changes)
SteamOS has a read-only system partition that updates replace, so install only into your home directory.
```
curl -LsSf https://astral.sh/uv/install.sh | sh          # uv (Python manager), then open a new shell
git --version                                            # git is present on SteamOS
curl -fsSL https://claude.ai/install.sh | bash           # Claude CLI, lands in ~/.local/bin
claude --version
```
Then log in: run `claude` and follow the prompts (it prints a link; open it in a browser on any device, sign in with
the same subscription as today). Official install notes: [Claude Code docs](https://code.claude.com/docs/en/setup).
Never paste tokens into chats or files.

Optional but needed for encrypted offsite backups and secret moves: the `age` binary (⚠ needs a no-root way, for
example a release binary in `~/.local/bin`; check with Claude when you get here).

### A4. Tailscale (the one that needs care)
Do **not** install Tailscale with the system package manager: Tailscale's own Steam Deck post warns it breaks after a
SteamOS update ([Tailscale](https://tailscale.com/blog/steam-deck)). Two community ways that survive updates:
- the **deck-tailscale** project, which installs Tailscale as a systemd system extension
  ([repo](https://github.com/chrisportela/deck-tailscale)), or
- a **home-directory install** running `tailscaled` as a user service
  ([guide](https://hackernoon.com/installing-tailscale-on-the-steam-deck)); it still needs the `deck` password for one
  `sudo` step.
Ask Claude to walk this one with you over SSH (⚠ the details change between SteamOS releases). Done when
`tailscale status` shows the Deck in your tailnet and the laptop can `ssh deck@<tailnet-name>`.
Re-check after the first SteamOS update.

## Phase B: install Jarvis on the Deck and rehearse

### B1. Get the code and dependencies
```
git clone <repo-url> ~/jarvis && cd ~/jarvis
uv sync --extra voice        # voice messages; add --extra wake for the kiosk's wake word
```
Config files (`config.yaml`, `.env`, `agents.yaml`, `workspace/`, `data/`) are **not** in Git and never will be; they
arrive through the migration archive.

### B2. Keep it running across logouts and reboots
```
loginctl enable-linger "$USER"           # once; without it the user service stops when you log out
```
Jarvis installs itself as a systemd user service (`Type=notify`, watchdog, restart on failure); see
`docs/platforms.md`.

### B3. Rehearse with a copy (the Mac keeps serving)
On the **Mac** (the source keeps running):
```
uv run python -m personal_claude_assistant.util.secrets config.yaml   # copies Keychain items into data/secrets.json (never prints values)
uv run jarvis-instances migrate pack <name> --include-secrets --age-recipient <age public key> --out ~/<name>.tar.gz.age
scp ~/<name>.tar.gz.age deck@<tailnet-name>:~/
```
(`--include-secrets` needs the `age` binary and refuses a plain archive. Without secrets, leave both flags out and
re-enter the secrets on the Deck.)
On the **Deck**:
```
cd ~/jarvis
uv run jarvis-instances migrate unpack ~/<name>.tar.gz.age --as <name> --age-identity <key file>      # DRY RUN
```
Read the output: target folder, free space, path rewrites, features that are unavailable on Linux, secrets present.
Nothing changes until you add `--apply`. After `--apply` the tool verifies checksums, `PRAGMA integrity_check` and
row counts, then **does not start** the instance.
`--apply` also registers the instance on the Deck (port from the manifest or `dashboard.port`).
Then fix what the dry run flagged, in the Deck's copy only:
- **Agent project folders:** an agent whose `path` does not exist on the Deck makes the app refuse to start
  ("agent '...': path ... is not a directory"). Point it at the Deck (the `debugger` agent's path becomes the
  Deck's clone, for example `~/jarvis`), or remove agents whose folders stay on the Mac (mail organizer, job hunt).
- **Mac-only paths** such as `backup.offsite` (disk and key file), `nightshift.repo`, rules/tracker files: fix or
  switch the feature off.
- **`dashboard.public_url`:** still the old machine's name. Set it to the Deck's name at the cutover (the start
  check's `tailscale` item fetches `<public_url>/healthz`, so until then it tests the old machine).
Start it: `uv run jarvis-instances start <name>` (writes the systemd user unit, enables and starts it).
Check afterwards:
- `uv run jarvis-instances list` and `systemctl --user status personal-claude-assistant-<name>` (`active (running)`,
  `NRestarts=0`).
- The application log is `~/.local/state/personal-claude-assistant-<name>/assistant-<date>.log`; look for
  `start check ok (db, healthz, tailscale, agent)` about 20 seconds after the start. (`~/.local/state/personal-claude-assistant-<name>.log` only
  holds stderr warnings and tracebacks, for example when the app dies at startup.)
- `curl localhost:<port>/healthz` answers `{"ok":true,"ready":true}`.
Errors about the calendar, mail or other connections are expected until the secrets are moved (not part of the
rehearsal).

### B4. Don't let the rehearsal talk to the world
The Deck copy has the same Discord, mail and calendar credentials as the live instance. In the rehearsal config turn
the outgoing channels and automations **off** (Discord, mail listener, autonomy that sends, nightly jobs) so two
servers do not answer the same messages. Claude can prepare a rehearsal config diff for you.

## Phase C: the parallel week
- Use the Deck copy only from the laptop (`ssh`, or the dashboard over Tailscale). The phones stay on the Mac.
- On the laptop run the watchdog against the Deck: `scripts/jarvis_watch.py` (see `docs/monitoring.md`).
- Check daily: start check, doctor, logs, nothing red. Fix what breaks; re-pack and re-apply as often as you like.

## Phase D: cutover (pick a quiet evening, about 30 minutes)
1. Install the newest app (with **Change server**) on every phone first. Open Connections > "Jarvis server" and
   confirm the button exists.
2. Mac: `uv run jarvis-instances stop <name>`. The Mac instance stays stopped from here on.
3. Mac: final `migrate pack` (same command as B3). `scp` it to the Deck.
4. Deck: `migrate unpack ... --apply`, re-enable the channels you turned off in B4, start the instance, wait for
   `start check ok`.
5. Each phone: Connections > "Jarvis server" > **Change server**, enter `<tailnet-name>` (or its full URL). The app
   checks the new server with the existing token and only then switches; if it says the server does not know the phone,
   re-pair by QR. Send a chat message and tick a todo as a test.
6. Laptop: `python3 scripts/jarvis_watch.py install --server ...` (`docs/monitoring.md`), so you hear when the Deck goes
   down, also after a reboot of the laptop.

## Phase E: afterwards
- Keep the Mac folder untouched for 7 days. **Rollback**: stop the Deck instance, start the Mac instance, and on each
  phone use **Change server** to go back.
- After the first SteamOS update: check `sshd`, Tailscale, linger and `jarvis-instances list`.
- Later: the Raspberry Pi follows with the same steps.

## Updating the Deck
From the laptop, after a release (details and the way back: [updating.md](updating.md)):

    scripts/update_server.sh --host <ssh-host> --dir '~/jarvis' --dry-run
    scripts/update_server.sh --host <ssh-host> --dir '~/jarvis'

## Kiosk wake word (optional)
"Hey Jarvis" on the Deck's kiosk screen (details: docs/kiosk.md, "Wake word"). From the laptop, a dry run prints the
steps (`uv sync --extra voice --extra wake`, `uv run assistant kiosk wake-setup`); `--apply` runs them over SSH:

    scripts/kiosk_wake_setup_deck.sh <ssh-host> [--apply] [--dir <repo dir on the Deck>]

Then set `kiosk.wake_word.enabled: true` in the Deck's `config.yaml` and restart the server (the script does neither).

## When something breaks
| Symptom | First thing to check |
|---|---|
| Deck unreachable by SSH | Is it awake? (suspend setting, A1), `tailscale status` |
| Instance does not start | `systemctl --user status personal-claude-assistant-<name>`, then the instance log under `~/.local/state/` (the unit logs to that file, not the journal) |
| Service stops after logout | `loginctl enable-linger "$USER"` was not run |
| Feature missing on Linux | The doctor lists Mac-only features as inactive: expected |
| Phone cannot connect after the move | Change server: is the new address reachable from the phone (Tailscale on)? |
