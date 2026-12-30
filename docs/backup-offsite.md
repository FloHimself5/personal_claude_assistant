# Off-machine encrypted backup

After each nightly local backup the newest dated folder is packed (tar.gz + sha256 manifest), encrypted with the
`age` binary (`brew install age`; a clear error is logged if it is missing) and copied to:

- an external disk folder (`disk_path`; skipped with a note while not mounted), and/or
- a generic command (`command`, rclone style, `{file}` / `{name}` placeholders).

The copy holds everything the local backup has, so also the workspace (memory, files), the masked config
files and the documents (library, receipts); it is encrypted as a whole before it leaves the machine. It holds no `.env` and no tokens either.
Restoring: `docs/restore.md`.

Nothing readable is ever sent: without a recipient there is no copy, and before sending the file must start like
`age` output; otherwise nothing goes out and an alert follows.

**Space for documents:** every copy is complete, because encrypted copies cannot share files. 1 GB of documents
adds about 1 GB to each kept copy, so about 11 GB with the default retention, and 1 GB of upload per night. Packing
needs twice the size of the backup for a short time, in the backup folder. If that or the external disk
is too small, the copy goes out without documents and an alert says so. An upload may take one hour. To keep
documents off the remote copy set `backup.offsite.documents: false`.

Retention on the remote copy: `keep_daily` 7 / `keep_weekly` 4 (disk files are pruned directly; a command remote
needs `list_command` and `prune_command`).

Keys: encryption needs only the public recipient (`recipient` or `recipient_keychain`). The private identity
(`identity_file` or `identity_keychain`) is needed only for the restore test; keep it off the machine's backup disk.
Nothing is printed or stored in the repo. The `*_keychain` settings read the macOS Keychain; on Linux and
Windows the same service/account is read through `keyring` (`uv sync --extra secrets`, store it with
`uv run keyring set <service> <account>`).

- `/backup` shows the off-machine status; `/backup verify` decrypts the newest remote copy into a temp dir,
  checks the manifest checksums (documents too) and opens every database (integrity_check).
- A failed push or verify sets the backup failing state: an alert notice (by day, repeated every 3 days), a
  "Needs you" entry, the morning-briefing line and the doctor check "Backup: last success" report it.

Setup: `age-keygen -o key.txt`, put the `age1...` public key in `backup.offsite.recipient` of the git-ignored
`config.yaml`, store `key.txt` offline (and in the Keychain if you like). See the commented example in
`config.example.yaml`.
