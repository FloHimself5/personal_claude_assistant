# Contributing

## Setup and tests

- Python 3.12+ and [uv](https://docs.astral.sh/uv/): `uv sync`
- Tests: `uv run pytest -q` (`tests/test_app_boot.py` must stay green)
- Lint: `uv run ruff check . --fix && uv run ruff format .`
- Android (only if you touch `android/`): `cd android && ./gradlew :app:testDebugUnitTest :app:assembleDebug` (JDK 17)
- Privacy gate: `python3 scripts/privacy_gate.py`

CI runs all of these on every pull request (see `docs/ci.md`).

## Rules

- **Never commit personal data**: names, emails, IDs, tokens, hostnames, IPs or local paths.
  Personal config lives only in git-ignored files (`config.yaml`, `.env`, `agents.yaml`,
  `workspace/`, `data/`, `private/`); commit `*.example*` templates instead. Use
  `example.com`, `192.0.2.x` / `203.0.113.x` and `<name>` placeholders in docs and tests.
- No telemetry or analytics SDKs, ever.
- New features are a `Feature` registered in the core registry (see `docs/map.md`); channels
  and plugins depend only on `core/interfaces.py`.
- Every change comes with tests for the new behavior, ruff clean, tests green.
- Python type hints, small modules, no new dependencies without a stated reason.
- Say in the pull request what changes for the user; the `CHANGELOG.md` entry is written at the release.
- Change the page in `docs/` that describes what you touched ([docs/README.md](docs/README.md) lists them).
