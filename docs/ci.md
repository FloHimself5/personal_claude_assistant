# CI and privacy gate

Workflow: `.github/workflows/ci.yml` (push and pull requests to `main`, `contents: read` only).

| Job | What it does |
|---|---|
| `python` | `uv sync --frozen`, `ruff check`, `ruff format --check`, `pytest -q` (includes `tests/test_app_boot.py`) |
| `android` | JDK 17, Android SDK, `./gradlew :app:testDebugUnitTest :app:assembleDebug`, uploads the debug APK as artifact `app-debug-apk` (14 days) |
| `privacy` | gitleaks over the full history, then `scripts/privacy_gate.py` |

## Privacy gate

`scripts/privacy_gate.py` scans every tracked text file and the name of every tracked file
(also of images and archives, whose content it skips; a finding in a name is reported as
line 0). Generic checks (always on): emails
outside example/noreply domains, private and Tailscale-range IPv4 addresses, absolute home
paths (macOS, Linux and Windows home directories), token-looking strings and private keys, bank
account numbers (IBANs with a valid check sum; the textbook samples are fine), 17-19 digit
numbers that can be a real Discord user/channel/server id (the time stamp inside is not in the
future; hand-typed fakes with `12345` or five equal digits in a row are fine), and a
no-telemetry check (analytics/crash-reporting SDKs or hosts in `src/` and `android/`).
Run it locally: `python3 scripts/privacy_gate.py`.

False positives (fake test data, emulator address, API routes) are listed in
`.privacy-gate-allow`: `glob` skips a file, `glob::regex` skips matching lines. It must hold
generic patterns only, never personal data.

### Personal patterns (secret)

Real names, addresses, hostnames etc. must never be in the repo. Put them in a repository
secret instead:

1. GitHub: Settings > Secrets and variables > Actions > New repository secret.
2. Name `PRIVACY_PATTERNS`; value: one regex per line (for example your surname, street,
   phone number, tailnet name).
3. The job passes it as an env var; hits print only `file:line`, not the matched text.

Fork pull requests do not receive secrets, so there only the generic checks run. For local
runs: `PRIVACY_PATTERNS="$(cat private/patterns.txt)" python3 scripts/privacy_gate.py`
(keep that file git-ignored).

## Recommended branch protection (you set this in GitHub)

For `main`: require a pull request, require the status checks `python`, `android` and
`privacy` to pass, require branches to be up to date, block force pushes. Under Settings >
Actions > General, require approval for workflows from outside collaborators.
