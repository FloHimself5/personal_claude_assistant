package io.github.jarvis.companion.vault

import io.github.jarvis.companion.data.Api
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.json.JSONObject

data class VaultConfig(val kdf: VaultCrypto.Kdf, val checkNonce: String, val checkCt: String)

data class VaultEntry(
    val id: String,
    /** Plaintext name (decrypted here when hidden; null when it can't be decrypted with the current key). */
    val name: String?,
    val hidden: Boolean,
    val mime: String,
    val size: Long,
    val createdAt: String,
    val kdf: VaultCrypto.Kdf,
    val nonce: String,
)

/** JSON shapes of `/api/v1/vault` (docs/app-api.md). Pure: unit-tested. */
object VaultJson {
    fun kdf(o: JSONObject) = VaultCrypto.Kdf(o.getString("kdf"), o.getInt("iterations"), o.getString("salt"))

    fun kdfJson(k: VaultCrypto.Kdf): JSONObject = JSONObject().put("kdf", k.kdf).put("iterations", k.iterations).put("salt", k.salt)

    fun config(o: JSONObject?): VaultConfig? =
        o?.let { VaultConfig(kdf(it.getJSONObject("kdf")), it.getString("check_nonce"), it.getString("check_ct")) }

    fun configBody(kdf: VaultCrypto.Kdf, check: VaultCrypto.Sealed): JSONObject =
        JSONObject().put("kdf", kdfJson(kdf)).put("check_nonce", check.nonce).put("check_ct", VaultCrypto.b64(check.ciphertext))

    /** Decrypts a hidden name with [key] when given (and the item uses the same KDF salt). */
    fun entry(o: JSONObject, key: ByteArray?, keySalt: String?): VaultEntry {
        val id = o.getString("id")
        val kdf = kdf(o.getJSONObject("kdf"))
        val hidden = o.optBoolean("hidden")
        val name = if (!hidden) o.optString("name") else if (key == null || kdf.salt != keySalt) null else
            runCatching { VaultCrypto.openName(key, id, o.getString("name_nonce"), o.getString("name_ct")) }.getOrNull()
        return VaultEntry(id, name, hidden, o.optString("mime", "application/octet-stream"), o.optLong("size"), o.optString("created_at"), kdf, o.getString("nonce"))
    }

    /** Name fields: plaintext, or (hidden) only the name encrypted with [key]. */
    fun nameFields(o: JSONObject, key: ByteArray, id: String, name: String, hidden: Boolean): JSONObject {
        if (!hidden) return o.put("name", name).put("hidden", false)
        val s = VaultCrypto.sealName(key, id, name)
        return o.put("name", "").put("hidden", true).put("name_nonce", s.nonce).put("name_ct", VaultCrypto.b64(s.ciphertext))
    }

    /** Upload body: everything encrypted with [key]; the plaintext never leaves this function. */
    fun itemBody(key: ByteArray, kdf: VaultCrypto.Kdf, id: String, name: String, hidden: Boolean, mime: String, plaintext: ByteArray): JSONObject {
        val sealed = VaultCrypto.encrypt(key, plaintext, VaultCrypto.aadItem(id))
        val o = JSONObject()
            .put("mime", mime)
            .put("size", plaintext.size)
            .put("kdf", kdfJson(kdf))
            .put("nonce", sealed.nonce)
            .put("data", VaultCrypto.b64(sealed.ciphertext))
        return nameFields(o, key, id, name, hidden)
    }
}

/** Vault operations against the server; encryption/decryption always on this phone. */
class VaultRepo(private val api: Api) {
    suspend fun index(key: ByteArray?, keySalt: String?): Pair<VaultConfig?, List<VaultEntry>> {
        val o = api.vaultIndex()
        val cfg = VaultJson.config(o.optJSONObject("config"))
        val arr = o.optJSONArray("items")
        val items = (0 until (arr?.length() ?: 0)).map { VaultJson.entry(arr!!.getJSONObject(it), key, keySalt) }
        return cfg to items
    }

    suspend fun derive(pass: CharArray, kdf: VaultCrypto.Kdf): ByteArray =
        withContext(Dispatchers.Default) { VaultCrypto.deriveKey(pass, kdf) }

    /** New vault: fresh salt, key, check value. Returns (key, config). */
    suspend fun setup(pass: CharArray): Pair<ByteArray, VaultConfig> {
        val kdf = VaultCrypto.newKdf()
        val key = derive(pass, kdf)
        val check = VaultCrypto.makeCheck(key)
        api.vaultSetConfig(VaultJson.configBody(kdf, check))
        return key to VaultConfig(kdf, check.nonce, VaultCrypto.b64(check.ciphertext))
    }

    /** The key for [pass], or null when the passphrase is wrong. */
    suspend fun unlock(cfg: VaultConfig, pass: CharArray): ByteArray? {
        val key = derive(pass, cfg.kdf)
        return if (VaultCrypto.verifyCheck(key, cfg.checkNonce, cfg.checkCt)) key else { key.fill(0); null }
    }

    suspend fun add(key: ByteArray, kdf: VaultCrypto.Kdf, name: String, mime: String, plaintext: ByteArray, hidden: Boolean = false): String {
        val id = VaultCrypto.newId()
        val body = withContext(Dispatchers.Default) { VaultJson.itemBody(key, kdf, id, name, hidden, mime, plaintext) }
        api.vaultPut(id, body)
        return id
    }

    suspend fun open(key: ByteArray, e: VaultEntry): ByteArray {
        val blob = api.vaultBlob(e.id)
        return withContext(Dispatchers.Default) { VaultCrypto.decrypt(key, e.nonce, blob, VaultCrypto.aadItem(e.id)) }
    }

    suspend fun rename(key: ByteArray, e: VaultEntry, name: String, hidden: Boolean) {
        api.vaultRename(e.id, VaultJson.nameFields(JSONObject(), key, e.id, name, hidden))
    }

    suspend fun delete(e: VaultEntry) = api.vaultDelete(e.id)

    /**
     * Re-wrap: every item is downloaded, decrypted with [oldKey] and re-encrypted with the new key (same id), then the
     * new config is stored. Items are replaced one by one, so an interrupted run leaves some items on the old salt;
     * running it again with the same old passphrase finishes them. Returns (key, config).
     */
    suspend fun changePassphrase(oldKey: ByteArray, items: List<VaultEntry>, newPass: CharArray, progress: (Int, Int) -> Unit): Pair<ByteArray, VaultConfig> {
        val kdf = VaultCrypto.newKdf()
        val key = derive(newPass, kdf)
        items.forEachIndexed { i, e ->
            progress(i, items.size)
            val name = e.name ?: error("an item can't be read with the current passphrase")
            val plain = open(oldKey, e)
            try {
                val body = withContext(Dispatchers.Default) { VaultJson.itemBody(key, kdf, e.id, name, e.hidden, e.mime, plain) }
                api.vaultPut(e.id, body)
            } finally {
                plain.fill(0)
            }
        }
        val check = VaultCrypto.makeCheck(key)
        api.vaultSetConfig(VaultJson.configBody(kdf, check))
        return key to VaultConfig(kdf, check.nonce, VaultCrypto.b64(check.ciphertext))
    }
}
