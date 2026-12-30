# Security policy

## Reporting a vulnerability

Please do not open a public issue for security problems. Report privately through GitHub: open the
repository's **Security** tab and choose **Report a vulnerability**. Include steps to reproduce, the affected version
(`VERSION`) and the impact. This is a one-person project: expect an answer within a few days, and fixes only for the
newest version.

## Scope and design notes

- The assistant is self-hosted; secrets live in git-ignored `.env` / `config.yaml` and are
  never logged unmasked. The Claude CLI processes (chat agent, delegated agents and whatever
  they start) get the assistant's own keys from `.env` empty (`util/child_env.py`).
- The app API is token-authenticated and meant for a private network (for example a VPN),
  not the open internet.
- The repo is public: CI runs gitleaks and a personal-data gate (`docs/ci.md`). If you
  find personal data or a credential in the history, report it the same way.
- There is no telemetry; see [PRIVACY.md](PRIVACY.md). The whole model: [docs/security.md](docs/security.md).
