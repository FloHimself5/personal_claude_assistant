package io.github.jarvis.companion.vault

import java.security.SecureRandom
import java.util.Base64
import javax.crypto.Cipher
import javax.crypto.SecretKeyFactory
import javax.crypto.spec.GCMParameterSpec
import javax.crypto.spec.PBEKeySpec
import javax.crypto.spec.SecretKeySpec

/**
 * Vault format v1 (docs/vault.md), shared with the browser page (dashboard/static/vault.js):
 * key = PBKDF2-HMAC-SHA256(passphrase UTF-8, 16-byte salt, ≥600k iterations) → 32 bytes;
 * content = AES-256-GCM, fresh 12-byte nonce, 128-bit tag appended; AAD binds the ciphertext to its item id.
 * PBKDF2 because both the JVM (no extra library) and WebCrypto have it; Argon2id would need a native lib here and
 * a WASM lib in the browser. Pure JVM: unit-tested against the fixed vector in docs/vault-test-vector.json.
 */
object VaultCrypto {
    const val KDF = "pbkdf2-sha256"
    const val ITERATIONS = 600_000
    const val SALT_BYTES = 16
    const val NONCE_BYTES = 12
    const val KEY_BYTES = 32
    const val TAG_BITS = 128
    const val CHECK_PLAIN = "jarvis-vault-check"

    private val random = SecureRandom()

    data class Kdf(val kdf: String = KDF, val iterations: Int = ITERATIONS, val salt: String)

    data class Sealed(val nonce: String, val ciphertext: ByteArray)

    fun aadItem(id: String) = "jarvis-vault/v1/item/$id".toByteArray(Charsets.UTF_8)
    fun aadName(id: String) = "jarvis-vault/v1/name/$id".toByteArray(Charsets.UTF_8)
    fun aadCheck() = "jarvis-vault/v1/check".toByteArray(Charsets.UTF_8)

    fun b64(bytes: ByteArray): String = Base64.getEncoder().encodeToString(bytes)
    fun unb64(s: String): ByteArray = Base64.getDecoder().decode(s)

    fun randomBytes(n: Int) = ByteArray(n).also { random.nextBytes(it) }

    /** 32 lowercase hex chars: the item id (chosen here, so the AAD is known before the upload). */
    fun newId(): String = randomBytes(16).joinToString("") { "%02x".format(it) }

    fun newKdf(iterations: Int = ITERATIONS) = Kdf(KDF, iterations, b64(randomBytes(SALT_BYTES)))

    /** The raw AES key. [passphrase] is not kept; callers wipe their own copy. */
    fun deriveKey(passphrase: CharArray, kdf: Kdf): ByteArray {
        require(kdf.kdf == KDF) { "unsupported kdf ${kdf.kdf}" }
        require(kdf.iterations >= ITERATIONS) { "too few iterations" }
        val spec = PBEKeySpec(passphrase, unb64(kdf.salt), kdf.iterations, KEY_BYTES * 8)
        try {
            return SecretKeyFactory.getInstance("PBKDF2WithHmacSHA256").generateSecret(spec).encoded
        } finally {
            spec.clearPassword()
        }
    }

    private fun cipher(mode: Int, key: ByteArray, nonce: ByteArray, aad: ByteArray): Cipher =
        Cipher.getInstance("AES/GCM/NoPadding").apply {
            init(mode, SecretKeySpec(key, "AES"), GCMParameterSpec(TAG_BITS, nonce))
            updateAAD(aad)
        }

    /** [nonce] only for test vectors; normally a fresh random one. Never reuse a nonce with the same key. */
    fun encrypt(key: ByteArray, plaintext: ByteArray, aad: ByteArray, nonce: ByteArray = randomBytes(NONCE_BYTES)): Sealed =
        Sealed(b64(nonce), cipher(Cipher.ENCRYPT_MODE, key, nonce, aad).doFinal(plaintext))

    /** Throws (AEADBadTagException) on a wrong key, a wrong id or tampered data. */
    fun decrypt(key: ByteArray, nonce: String, ciphertext: ByteArray, aad: ByteArray): ByteArray =
        cipher(Cipher.DECRYPT_MODE, key, unb64(nonce), aad).doFinal(ciphertext)

    /** The check value stored with the config: lets any client tell a wrong passphrase from damaged data. */
    fun makeCheck(key: ByteArray): Sealed = encrypt(key, CHECK_PLAIN.toByteArray(Charsets.UTF_8), aadCheck())

    fun verifyCheck(key: ByteArray, nonce: String, ct: String): Boolean =
        runCatching { String(decrypt(key, nonce, unb64(ct), aadCheck()), Charsets.UTF_8) == CHECK_PLAIN }.getOrDefault(false)

    fun sealName(key: ByteArray, id: String, name: String): Sealed = encrypt(key, name.toByteArray(Charsets.UTF_8), aadName(id))

    fun openName(key: ByteArray, id: String, nonce: String, ct: String): String =
        String(decrypt(key, nonce, unb64(ct), aadName(id)), Charsets.UTF_8)

    /** Passphrase rules for setup: long enough to resist offline guessing of a stolen vault.db. */
    fun passphraseProblem(p: CharArray, confirm: CharArray): PassProblem? = when {
        p.size < 10 -> PassProblem.TOO_SHORT
        !p.contentEquals(confirm) -> PassProblem.MISMATCH
        else -> null
    }

    enum class PassProblem { TOO_SHORT, MISMATCH }
}
