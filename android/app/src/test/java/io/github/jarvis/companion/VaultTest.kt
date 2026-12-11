package io.github.jarvis.companion

import io.github.jarvis.companion.share.Destination
import io.github.jarvis.companion.share.ShareParser
import io.github.jarvis.companion.vault.VaultCrypto
import io.github.jarvis.companion.vault.VaultIntent
import io.github.jarvis.companion.vault.VaultJson
import org.json.JSONObject
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Test
import java.io.File

/** Vault crypto against the fixed vector shared with the browser page (docs/vault-test-vector.json), KDF params, intent rule. */
class VaultTest {
    private val vector: JSONObject by lazy {
        // unit tests run in android/app; the vector lives in the repo's docs/
        val f = listOf(File("../../docs/vault-test-vector.json"), File("../docs/vault-test-vector.json"), File("docs/vault-test-vector.json")).first { it.exists() }
        JSONObject(f.readText())
    }
    private val kdf get() = VaultJson.kdf(vector.getJSONObject("kdf"))
    private val key by lazy { VaultCrypto.deriveKey(vector.getString("passphrase").toCharArray(), kdf) }
    private val id get() = vector.getString("id")

    @Test
    fun kdfParams() {
        assertEquals("pbkdf2-sha256", VaultCrypto.KDF)
        assertTrue(VaultCrypto.ITERATIONS >= 600_000)
        val k = VaultCrypto.newKdf()
        assertEquals(VaultCrypto.ITERATIONS, k.iterations)
        assertEquals(16, VaultCrypto.unb64(k.salt).size)
        assertNotEquals(k.salt, VaultCrypto.newKdf().salt)
        assertEquals(600_000, kdf.iterations)
        assertEquals(32, key.size)
        try {
            VaultCrypto.deriveKey("x".toCharArray(), kdf.copy(iterations = 1000))
            fail("weak KDF accepted")
        } catch (_: IllegalArgumentException) {
        }
    }

    @Test
    fun decryptsTheSharedVector() {
        val pt = VaultCrypto.decrypt(key, vector.getString("nonce"), VaultCrypto.unb64(vector.getString("ciphertext")), VaultCrypto.aadItem(id))
        assertEquals(vector.getString("plaintext"), String(pt, Charsets.UTF_8))
        assertEquals(vector.getString("name"), VaultCrypto.openName(key, id, vector.getString("name_nonce"), vector.getString("name_ct")))
        assertTrue(VaultCrypto.verifyCheck(key, vector.getString("check_nonce"), vector.getString("check_ct")))
    }

    @Test
    fun encryptsTheSameAsTheBrowser() {
        val nonce = VaultCrypto.unb64(vector.getString("nonce"))
        val sealed = VaultCrypto.encrypt(key, vector.getString("plaintext").toByteArray(), VaultCrypto.aadItem(id), nonce)
        assertEquals(vector.getString("ciphertext"), VaultCrypto.b64(sealed.ciphertext))
    }

    @Test
    fun wrongPassphraseIdOrTamperingFails() {
        val wrong = VaultCrypto.deriveKey("wrong passphrase".toCharArray(), kdf)
        assertFalse(VaultCrypto.verifyCheck(wrong, vector.getString("check_nonce"), vector.getString("check_ct")))
        val ct = VaultCrypto.unb64(vector.getString("ciphertext"))
        for ((k, aad, data) in listOf(
            Triple(wrong, VaultCrypto.aadItem(id), ct),
            Triple(key, VaultCrypto.aadItem("ff".repeat(16)), ct),
            Triple(key, VaultCrypto.aadItem(id), ct.copyOf().also { it[0] = (it[0].toInt() xor 1).toByte() }),
        )) {
            try {
                VaultCrypto.decrypt(k, vector.getString("nonce"), data, aad)
                fail("decrypted with a wrong key, id or data")
            } catch (_: javax.crypto.AEADBadTagException) {
            }
        }
    }

    @Test
    fun roundTripWithFreshNonces() {
        val data = ByteArray(5000) { it.toByte() }
        val a = VaultCrypto.encrypt(key, data, VaultCrypto.aadItem(id))
        val b = VaultCrypto.encrypt(key, data, VaultCrypto.aadItem(id))
        assertNotEquals(a.nonce, b.nonce)
        assertArrayEquals(data, VaultCrypto.decrypt(key, a.nonce, a.ciphertext, VaultCrypto.aadItem(id)))
        assertEquals(32, VaultCrypto.newId().length)
    }

    @Test
    fun uploadBodyCarriesNoPlaintext() {
        val secret = "TOTP backup 9876-5432"
        val body = VaultJson.itemBody(key, kdf, id, "codes.txt", hidden = true, mime = "text/plain", plaintext = secret.toByteArray())
        val s = body.toString()
        assertFalse(s.contains("9876"))
        assertFalse(s.contains("codes.txt"))
        assertEquals("", body.getString("name"))
        val entry = VaultJson.entry(body.put("id", id).put("created_at", "2026-01-01T00:00:00+00:00"), key, kdf.salt)
        assertEquals("codes.txt", entry.name)
        assertNull(VaultJson.entry(body, null, null).name)
        val plain = VaultCrypto.decrypt(key, body.getString("nonce"), VaultCrypto.unb64(body.getString("data")), VaultCrypto.aadItem(id))
        assertEquals(secret, String(plain))
    }

    @Test
    fun passphraseRules() {
        assertEquals(VaultCrypto.PassProblem.TOO_SHORT, VaultCrypto.passphraseProblem(CharArray(0), CharArray(0)))
        assertEquals(null, VaultCrypto.passphraseProblem("a".toCharArray(), "a".toCharArray()))
        assertEquals(VaultCrypto.PassProblem.MISMATCH, VaultCrypto.passphraseProblem("long enough one".toCharArray(), "long enough two".toCharArray()))
        assertNull(VaultCrypto.passphraseProblem("long enough one".toCharArray(), "long enough one".toCharArray()))
    }

    @Test
    fun intentRuleMatches() {
        for (t in listOf(
            "vault", "Vault", "put this in the vault", "Put this in the VAULT please", "to vault!", "🔒 vault",
            "tresor", "In den Tresor", "in den tresor damit", "Ab in den Tresor.", "geheim speichern", "Bitte GEHEIM SPEICHERN",
            "keep this secret", "sicher verwahren",
        )) assertTrue("should match: $t", VaultIntent.wantsVault(t))
    }

    @Test
    fun intentRuleNonMatches() {
        for (t in listOf(
            "", "   ", "what is this?", "save to my library", "vaulted ceiling photo", "Tresorraum Bank Rechnung",
            "Geheimnis", "speichern bitte", "default settings", "secretary letter",
        )) assertFalse("should not match: $t", VaultIntent.wantsVault(t))
    }

    @Test
    fun shareRouting() {
        assertTrue(ShareParser.toVault(Destination.VAULT, "", hasFiles = true))
        assertTrue(ShareParser.toVault(Destination.ASK, "in den Tresor", hasFiles = true))
        assertTrue(ShareParser.toVault(Destination.LIBRARY, "put this in the vault", hasFiles = true))
        assertFalse(ShareParser.toVault(Destination.ASK, "in den Tresor", hasFiles = false)) // plain text: a normal message
        assertFalse(ShareParser.toVault(Destination.RECEIPT, "vault", hasFiles = true))
        assertFalse(ShareParser.toVault(Destination.ASK, "what is this?", hasFiles = true))
        assertEquals("", ShareParser.message(Destination.VAULT, "x", "y"))
    }

    @Test
    fun chatNoteHasNamesOnly() {
        assertEquals("Saved 'codes.txt' to the vault 🔒", VaultIntent.chatNote(listOf("codes.txt")))
        assertTrue(VaultIntent.chatNote(listOf("a", "b")).startsWith("Saved 2 files"))
        assertEquals("", VaultIntent.chatNote(emptyList()))
    }
}
