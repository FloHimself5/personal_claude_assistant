# personal_claude_assistant

A small, self-hosted personal assistant on Discord, built on the
[Claude Agent SDK](https://github.com/anthropics/claude-agent-sdk-python). It chats with you in a personality you
define in Markdown files, keeps its own memory, looks things up on the web — and (planned) delegates real work to
your existing Claude Code project agents by starting sessions in their folders.

Status: **Phase 1** — Discord chat, personality/memory files, web search. See [PLAN.md](PLAN.md) for the roadmap.

- Setup: [docs/setup.md](docs/setup.md)
- Run: `uv run assistant`
- Tests: `uv run pytest`

Personal data (`config.yaml`, `.env`, `workspace/`, `data/`) is git-ignored; only `*.example*` templates are
committed.

## License

Copyright (C) 2026 FloHimself5

Licensed under the [GNU Affero General Public License v3.0](LICENSE) (AGPL-3.0-only). You may use, modify and
share it freely, including commercially, as long as any distributed or network-hosted version, including your
changes, is released under the AGPL too.

**Commercial license:** if you want to use this in a closed-source product or service, a separate commercial
license is available on request. Open an issue on GitHub to get in touch.
