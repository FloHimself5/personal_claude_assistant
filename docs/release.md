# Release checklist

`VERSION` (repo root) is the single source of truth. The Android `versionName` (`android/app/build.gradle.kts`)
and the server's reported version (`personal_claude_assistant.__version__`, `/status`) read it.
`pyproject.toml` must mirror it (the build backend needs a static version); `tests/test_version.py` fails when
they differ.

1. Bump `VERSION` (e.g. `0.4.10` -> `0.4.11`) and set the same value in `pyproject.toml`.
2. Android: raise `versionCode` in `android/app/build.gradle.kts` by one (it only ever counts up).
3. Add a `CHANGELOG.md` entry (date, what changed for the user).
4. Run `uv run python scripts/readme_refresh.py` (stats and version marker in `README.md`, feature table in
   `docs/features.md`; commit both). When screens changed, redo the pictures (`docs/images/README.md`).
5. `uv run ruff check . --fix && uv run ruff format . && uv run pytest -q`; `cd android && ./gradlew assembleDebug`.
6. Commit. For a new minor (`0.x.0`), review the README first (what it does, limits, quick start; `tests/test_readme.py`
   fails until the `readme-for` marker matches) and tag the commit: `git tag v0.x.0`.
7. After the push of commit and tag: publish the GitHub release for the tag, with the changelog entry as text and marked
   as latest: `gh release create v0.x.y --title "..." --notes-file <file>`. Visitors see releases, not tags.
8. Update the server, then publish the app to it: `scripts/publish_app.py <ssh-host>`
   ([updating.md](updating.md#the-phone-app)). Every phone is offered it; nothing installs without a tap.
