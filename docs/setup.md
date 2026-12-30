# Setup

The long version of the README's quick start. Two ways to talk to Jarvis: the Android app, Discord, or both. The example
configuration starts with the app and the web dashboard; Discord is an option.

## 1. Install
Requirements: Python 3.12+, [uv](https://docs.astral.sh/uv/); the Claude Code CLI the Agent SDK drives ships
with it. Per-OS install (Homebrew, apt, winget, Docker) and everything else the project uses:
[platforms.md](platforms.md).

```sh
git clone https://github.com/FloHimself5/personal_claude_assistant.git
cd personal_claude_assistant
uv sync                              # off Apple Silicon, for voice messages: uv sync --extra voice
cp config.example.yaml config.yaml
cp .env.example .env
cp agents.example.yaml agents.yaml   # optional: sub-agents
cp -r workspace.example workspace
```

`config.yaml`, `.env`, `agents.yaml` and `workspace/` are git-ignored — your personal data never gets committed.
A sub-agent whose folder does not exist stops the start, so leave `delegation.enabled: false` until `agents.yaml` names
real folders.

## 2. Claude access
**Subscription (default):** leave `ANTHROPIC_API_KEY` empty. The Agent SDK runs the Claude Code CLI, which uses
your claude.ai login. Sign in with `uv run jarvis-claude auth login` and check with
`uv run jarvis-claude auth status` (`"authMethod": "claude.ai"`). Usage counts against your
plan's limits; `/status` shows an API-equivalent cost estimate, not a bill. The login must belong to the same OS
user that runs the bot (matters when running it as a service).
Read Anthropic's current terms before you rely on this: the
[Agent SDK documentation](https://code.claude.com/docs/en/agent-sdk/overview) points developers to API keys, and
[plan limits](https://code.claude.com/docs/en/legal-and-compliance) assume ordinary use by one person.

**When the login expires (from the phone):** the admin instance checks the login at start, every
`claude_login.check_hours` and right after a reply shows an auth error. When the login is gone, it sends one
"Claude login needed" notice with an **Open login** button. Doing so opens the app's Server page, where the Claude
card shows "Claude: logged in (subscription) · checked HH:MM", and the same line appears on the admin console's
Secrets page. To log in, tap **Log in**, open the sign-in page, and paste the code it shows. The server drives
`claude auth login --claudeai` itself, so this also works on a headless machine such as a Raspberry Pi. Another way:
run `claude setup-token` on any computer and paste the token under **Use a long-lived token instead**. It is kept
in `<root>/shared/admin/claude_oauth_token` (or `data/` without instances) with mode 600 and loaded as
`CLAUDE_CODE_OAUTH_TOKEN`, so user instances on the same machine share it. An API key is never accepted there.
Only the admin can do this, and each step is audited. See `docs/app-api.md` for the routes.

**API key (alternative):** set `ANTHROPIC_API_KEY` in `.env` to bill the Anthropic API instead.

## 3. The app
The phone reaches the computer through [Tailscale](https://tailscale.com): install it on both, run
`tailscale serve --bg 8787` once and set `dashboard.public_url` in `config.yaml` to the address it prints
(`https://<your-computer>.<your-tailnet>.ts.net`). Build and install the app
([../android/README.md](../android/README.md)), start Jarvis (section 6), run `uv run app-pair` and scan the QR code.

Jarvis leaves Tailscale alone. If it should watch the connection, open the Tailscale app on a Mac and put the serve entry
back when it is missing, set `connectivity.enabled: true` and `connectivity.manage_serve: true`. In a configuration made
before 0.8.18 both are on unless you switched them off.

## 4. Discord (optional)
In `config.yaml`: `channels.discord.enabled: true`, `notify.target: discord` (or `both`) and, for the status board,
`discord_board.enabled: true`. Without a token Jarvis starts with the app alone, or not at all when the app is off.

1. https://discord.com/developers/applications → **New Application** (name = your assistant's name).
2. **Bot** tab → **Reset Token** → copy it into `.env` as `DISCORD_TOKEN`.
3. Same tab → **Privileged Gateway Intents** → enable **Message Content Intent**. Turn off **Public Bot**.
4. **OAuth2 → URL Generator**: scopes `bot`; permissions `Send Messages`, `Send Messages in Threads`,
   `Create Public Threads`, `Read Message History`, `View Channels`. Open the URL and add the bot to a private
   server of yours.
5. Discord **Settings → Advanced → Developer Mode** on. Right-click your name → **Copy User ID** → put it in
   `config.yaml` under `channels.discord.allowed_users`.
6. Optional: create a channel (e.g. `#assistant`), right-click → **Copy Channel ID** → `main_channel`.
   The bot answers every message there; in other channels only when @mentioned; DMs always.

## 5. Personality & memory
Edit the files in `workspace/`: `IDENTITY.md`, `SOUL.md` (character), `USER.md` (about you), `AGENTS.md` (rules),
`TOOLS.md`. A changed file reaches a running chat with the next message. `MEMORY.md` and `memory/` are filled by Jarvis.

## 6. Run
```sh
uv run assistant          # -v for debug logs, --config path/to/config.yaml
```
Write to it in the app, or send the bot a direct message. Commands: `/new`, `/status`, `/help` (lists all of them).
`http://127.0.0.1:8787/healthz` shows whether it is up; the dashboard is at `http://127.0.0.1:8787/login?token=...`, the
token is in `data/dashboard_token`.

## 7. Next steps
- Run it as a service: `python3 scripts/install_service.py` (launchd on macOS, systemd user unit on Linux;
  `uninstall`, `status`). Docker and Windows: [platforms.md](platforms.md).
- One instance per household member: [instances.md](instances.md) (`uv run jarvis-instances`).
- Phone app: [../android/README.md](../android/README.md) and [app-api.md](app-api.md).
- How it fits together: [architecture.md](architecture.md).
