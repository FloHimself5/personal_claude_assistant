# Plan

Where the project is heading and the decisions it stands on. What each version brought is in
[CHANGELOG.md](CHANGELOG.md), how it is built in [docs/architecture.md](docs/architecture.md).

The first design (December 2026: phases 1 to 5, Discord only, long idea lists) is finished or overtaken. The old text is
in the git history: `git show v0.8.9:PLAN.md`.

## Where it stands (0.8)

Server, Android app, wall kiosk and Mac admin app are in daily use in one household, on an always-on Linux machine.

## Next

- **0.9, home server:** the server as something you can set up once and forget. A run on a Raspberry Pi (the code is
  meant to stay portable, nothing has been tested there yet), an install that needs less hand work.
- **0.10, desktop app:** a real app for the Mac instead of a window around the web pages.
- **The app outside the author's household:** a release signing key and a ready-made download; Android's coming developer
  verification for apps from outside the Play Store; perhaps a Play internal test track.
- **Notifications without a permanent connection** (UnifiedPush or similar).
- **A slim install:** optional parts as extras, off by default ([docs/slim-install-migration.md](docs/slim-install-migration.md)).
- **Windows:** a first real run.

No dates: this is a spare-time project.

## Decisions that hold

| Decision | Choice | Why |
|---|---|---|
| Language | Python 3.12+, `uv` | Good async ecosystem, one lock file |
| Agent runtime | Claude Agent SDK | Same engine as Claude Code: tools, MCP, sessions, and it loads a project's own `CLAUDE.md` and settings |
| Helper agents | Separate sessions in the user's own project folders, listed in `agents.yaml` | Own context, own rules, own credentials; the main conversation sees only summaries |
| Storage | SQLite and Markdown files | Simple, can be looked at and backed up |
| Local first | Plain code wherever language is not needed | Costs nothing, works without Claude, keeps data at home |
| Several people | One process and folder per person, sharing only by explicit share points | Nobody reads the other's data by accident |
| Network | Loopback plus the owner's private network | No public address, no server of this project |
| Extension | One `Feature` per capability ([docs/plugins.md](docs/plugins.md)) | New things without changes to the core |
| Automatic actions | A level per kind, undo, and a list of things never done alone | Trust grows step by step |

## What stays private (git-ignored)

`.env`, `config.yaml`, `agents.yaml`, `workspace/` (personality, memory), `data/` (databases, logs), `private/`
(personal notes). Only `*.example*` templates are committed.
