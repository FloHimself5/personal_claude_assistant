# personal_claude_assistant — notes for Claude

Roadmap and design: `PLAN.md` (read only the section your task needs).

## Map
- `src/personal_claude_assistant/config.py` — pydantic settings from `config.yaml` + `.env`
- `core/interfaces.py` — `IncomingMessage`, `OutgoingMessage`, `Channel` protocol, `Plugin` base, `AppContext`
- `core/router.py` — allowlist, `/commands`, per-chat lock → agent
- `core/agent.py` — `MasterAgent` (Claude Agent SDK, `ClaudeSDKClient`), `AgentRunner` protocol, `AgentReply`
- `core/prompt.py` — system prompt from workspace files · `core/guard.py` — PreToolUse hook locking file tools to workspace
- `channels/discord_ch.py` — Discord adapter · `channels/text.py` — message splitting
- `main.py` — entry point (`uv run assistant`)
- `tests/` — pytest (asyncio auto mode); use fakes (`FakeChannel`, `FakeAgent`), never real Discord/Claude calls

## Commands
- `uv run pytest -q` · `uv run ruff check . --fix && uv run ruff format .` · `uv run assistant -v`

## Rules
- **Public repo: never commit personal data.** Personal config lives only in git-ignored `config.yaml`, `.env`,
  `agents.yaml`, `workspace/`, `data/`, `private/`. Commit `*.example*` templates instead. No real names,
  emails, IDs, tokens or local paths in code, tests, docs or commit messages.
- Channels and plugins depend only on `core/interfaces.py`; keep the core channel-agnostic.
- New features = plugin / MCP entry / skill / `agents.yaml` entry, not core changes, unless the core truly lacks a hook.
- Every change: tests for the new behavior, ruff clean, tests green.
- Python 3.12+, type hints, small modules, no new dependencies without saying why.

## Working as a subagent
Stay within the files your brief names; don't scan the repo. Finish with a ≤10-line report: what changed,
test/lint result, anything open. Don't commit or push — the main session does that.
