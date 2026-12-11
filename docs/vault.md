# Vault

A section of the library for secret files (2FA backup codes, recovery codes, key files). Jarvis can see the
**names** of vault files but never their contents: files are encrypted on the phone, and the server holds neither
the key nor any decryption code.

## How it works

| Where | What happens |
|---|---|
| Phone (Android) | Derives the key from your vault passphrase, encrypts every file before upload, decrypts in memory to view. |
| Server (`library/vault.py`) | Stores ciphertext blobs (`<data_dir>/vault/blobs/<id>.vblob`) and metadata in `<data_dir>/vault/vault.db`. No crypto code. |
| Jarvis (model + tools) | `vault_list` lists names, sizes, dates and the count (hidden names as "Hidden item"; says when the vault isn't set up). `/vault` shows the status and how to add / open. `file_list` / `file_find` also show vault items as `🔒 vault:<id> <name>` lines. Any attempt to read, open, send or summarise one returns "This file is in the vault; only you can open it in the app." |
| Dashboard `/vault` | Read-only page that downloads ciphertext and decrypts in the browser (WebCrypto) after you type the passphrase. |

**Format v1** (`android/.../vault/VaultCrypto.kt`, `dashboard/static/vault.js`):

- Key: PBKDF2-HMAC-SHA256(passphrase as UTF-8, 16-byte random salt, 600 000 iterations) → 32 bytes.
  PBKDF2 rather than Argon2id because both the JVM (no extra library) and WebCrypto support it natively; Argon2id
  would need a native library on Android and a WASM library in the browser. The server refuses fewer than 600 000
  iterations; the params are stored with the config and with each item.
- Content: AES-256-GCM, a fresh random 12-byte nonce per file, 128-bit tag appended. AAD
  `jarvis-vault/v1/item/<id>` binds the ciphertext to its item id (blobs can't be swapped).
- Hidden names: the name is encrypted the same way with AAD `jarvis-vault/v1/name/<id>`; Jarvis sees "Hidden item".
- Passphrase check: `jarvis-vault-check` encrypted with AAD `jarvis-vault/v1/check`, stored with the config so any
  client can tell a wrong passphrase from damaged data.
- Test vector: `docs/vault-test-vector.json` (fixed passphrase, salt, nonces). Decrypted and re-encrypted
  byte-identically by the Kotlin unit test (`VaultTest`) and by `vault.js` under Node (`tests/test_vault.py`).

**Phone details:** the derived key lives in memory while unlocked and is wiped on "Lock" and 2 minutes after the
vault screen leaves the foreground. "Unlock with fingerprint / screen lock" keeps a copy wrapped by an Android
Keystore key that requires a biometric or device-credential check (`setUserAuthenticationRequired`, 30 s validity,
invalidated by a new fingerprint). The passphrase hint stays on the phone. Vault screens use `FLAG_SECURE`. Viewing
decrypts to memory; "Save a copy" writes through the system file picker (SAF); camera photos are written to a private
cache file, encrypted, then overwritten and deleted. Changing the passphrase re-encrypts every file on the phone.

**Putting files in:** the Vault screen (Add → File / Photo / Note; tap an item for View, Save a copy, Rename, Hide name, Delete); "🔒 To vault" in the attach/share sheet; a note with
the attachment that asks for it ("vault", "put this in the vault", "Tresor", "in den Tresor", "geheim speichern" –
checked on the phone before anything is uploaded); or the "Jarvis Vault" share target. Locked or not set up → the
vault screen asks first; there is never a plaintext fallback. Jarvis then gets only `Saved '<name>' to the vault 🔒`.
**A file sent as a normal chat message is not secret** (it goes through media intake and the model).

**Kept out of:** media intake/OCR (vault uploads use their own endpoint), the `library` table, memory and recall
indexing, `send_file` / "open on Mac", diagnostics bundles and logs (item ids and sizes only). The nightly backup
copies `vault.db` and the `.vblob` ciphertext as stored.

## Threat model

Protects against:

- Jarvis / the model reading a vault file (it only ever gets names; tools refuse; blobs are never passed to it).
- Compromise of data at rest on the Mac or in its backups: an attacker gets ciphertext plus salt and must guess the
  passphrase against 600 000 PBKDF2 iterations per guess – so use a long passphrase (at least 10 characters
  enforced; a few random words is better).
- A server bug or a malicious change swapping blobs between items (AAD binds each blob to its id).

Does **not** protect against:

- A compromised phone while the vault is unlocked (or malware that captures the passphrase); same for the browser
  used for `/vault`.
- Someone who knows or guesses your passphrase.
- Names and metadata: names (unless hidden), sizes, types and dates are visible to the server and Jarvis.
- Copies you export ("Save a copy" is plaintext by design).
- Loss: **forgetting the passphrase makes the vault unrecoverable.** There is no reset.
