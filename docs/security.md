# Privacy and security model

How access, secrets and helper agents are restricted. What is sent where, row by row: [data-flows.md](data-flows.md).
Reporting a security problem: [SECURITY.md](../SECURITY.md).

- **Local by default.** Data lives in SQLite and Markdown on your machine. Speech-to-text and text-to-speech run
  locally. Collectors, reminders, the watchdog, the doctor and all widgets are deterministic code without model
  calls. There is no telemetry and no hosted backend.
- **What goes to Claude.** The conversation, the personality/memory prompt files, a short computed context line,
  and tool results the model asks for. Routine messages send only the collected facts for phrasing. Photos are
  re-encoded first, so only the pixels are sent and the file's metadata (position, device, time, comments)
  stays on the machine. Third-party APIs (transit, routing, weather, quotes) receive only the query they need,
  such as an address to route; the weather and the keyless route estimate get a coarse position.
- **Redaction.** Application logs are masked at write time (tokens, passwords, API keys, bearer headers,
  long URL secrets, e-mail addresses, IBANs) and the log files are readable by their owner only. Text that leaves the
  machine (error notes in chat, debug bundles for the debugger agent) additionally loses home folders, coordinates, phone numbers, hardware (MAC)
  addresses and personal config values. That agent is denied access to `.env`, `config.yaml`, `data/`,
  `workspace/` and token files.
- **Secrets.** Secrets live in a git-ignored `.env`, the macOS Keychain or, elsewhere, a file only its owner can read,
  never in the workspace or prompts. The Claude processes get the assistant's own keys empty.
  The repository contains only `*.example*` templates.
- **Network exposure.** The dashboard and app API bind to `127.0.0.1` and are exposed only to your own devices
  through `tailscale serve` (HTTPS on your tailnet). A connectivity watchdog keeps that serve entry in place.
- **Authentication.** Phones pair with a one-time, 10-minute QR code; the server stores only a SHA-256 hash of
  the device token, which the app keeps encrypted with an Android Keystore key and excludes from backups.
  Requests are rate limited per device; file links are HMAC-signed and expire. Discord access is limited to an
  allowlist of user IDs.
- **Shared screen.** A kiosk is a device of its own kind: routes and tools are allow-lists, everything else is refused by
  the server. No mail, money, health, calendar, memory or files; to-dos only as its screen shows them.
- **Location.** Used only by the Jarvis of the person it belongs to; no other person's Jarvis gets it, not even "home"
  or "away".
- **App updates.** The app installs only a file with its own package name and signing certificate and the announced
  checksum, and only after a tap.
- **Roles.** Each instance is an admin or a user. Admin-only commands refuse politely on user instances, system
  notices (errors, security, backup, plan alerts) go to the admin, and the admin's instance overview shows counts
  only, never chat, memory, health or money.
- **Security check and backups.** A nightly local scan (no model) looks for secrets in new files, loose
  permissions, repo leaks and symlinks leaving the workspace. Nightly backups (databases, memory, config,
  documents) stay on the machine unencrypted, leave secrets out and are restore-tested monthly; an encrypted copy
  elsewhere is optional ([backup-offsite.md](backup-offsite.md)).
- **Unofficial integrations.** Zepp and the Lidl Plus sync are off by default and documented as a risk.
- **Least privilege for agents.** Every sub-agent tool call is matched against its rules; unmatched calls need
  confirmation by default. Bash rules match command globs and never match commands containing shell
  metacharacters. Budgets and turn limits apply per task, per day and per instance.

See also [data-flows.md](data-flows.md) (every request that leaves the machine, with the setting and the code behind
it), [vault.md](vault.md) and [PRIVACY.md](../PRIVACY.md).
