package io.github.jarvis.companion.data

import org.json.JSONObject
import java.io.File

/** A read answered by [OfflineCache.cached]: [asOf] is when the data was fetched; [stale] = the network failed and this is the last good copy. */
data class Cached<T>(val value: T, val asOf: Long, val stale: Boolean)

/**
 * Last good server answers (JSON text by key, e.g. `lists`, `notes`, `money/summary`), so pages stay readable
 * without a connection. Every controller uses it in two or three lines:
 *
 *     val r = cache.cached("money/summary", ttlMs = 5 * 60_000, parse = MoneyParse::summary) { api.rawMoneySummary() }
 *     // r.value, r.asOf, r.stale  ->  show AsOfMarker(r.asOf, r.stale)
 *
 * Stored in app-private storage, capped in size, wiped on unpair (see AppViewModel). Mail content, vault data
 * and secrets are never stored ([OfflineCacheRules.allowed]).
 */
class OfflineCache(private val file: File, private val maxBytes: Int = MAX_BYTES) {
    private var data: JSONObject? = null

    @Synchronized
    fun get(key: String): String? = load().optJSONObject(key)?.optString("v")?.takeIf { it.isNotEmpty() }

    @Synchronized
    fun getJson(key: String): JSONObject? = get(key)?.let { runCatching { JSONObject(it) }.getOrNull() }

    /** When [key] was stored (ms), or null. */
    @Synchronized
    fun savedAt(key: String): Long? = load().optJSONObject(key)?.optLong("t")

    @Synchronized
    fun put(key: String, value: String, now: Long = System.currentTimeMillis()) {
        if (!OfflineCacheRules.allowed(key) || value.length > MAX_VALUE) return
        val d = load()
        d.put(key, JSONObject().put("v", value).put("t", now))
        val keys = d.keys().asSequence().toMutableList()
        var size = d.toString().length
        if (d.length() > MAX_KEYS || size > maxBytes) { // drop the oldest entries until it fits again
            keys.sortBy { d.optJSONObject(it)?.optLong("t") ?: 0L }
            for (k in keys) {
                if (d.length() <= MAX_KEYS && size <= maxBytes) break
                if (k == key) continue
                size -= d.optJSONObject(k)?.optString("v")?.length ?: 0
                d.remove(k)
            }
        }
        writeAtomic(file, d.toString())
    }

    fun put(key: String, value: JSONObject) = put(key, value.toString())

    /**
     * Fresh or last good. A copy younger than [ttlMs] is returned without asking the server (unless [force]);
     * otherwise [fetch] runs and its answer is stored. When [fetch] fails for lack of connection the last good
     * copy comes back with `stale = true`; with no copy (or a refusal like 4xx) the error is thrown.
     */
    suspend fun <T> cached(
        key: String,
        ttlMs: Long,
        now: () -> Long = System::currentTimeMillis,
        force: Boolean = false,
        parse: (String) -> T,
        fetch: suspend () -> String,
    ): Cached<T> {
        val at = savedAt(key)
        val old = get(key)
        if (!force && old != null && at != null && now() - at in 0 until ttlMs) {
            runCatching { parse(old) }.getOrNull()?.let { return Cached(it, at, false) }
        }
        try {
            val raw = fetch()
            val parsed = parse(raw)
            val t = now()
            put(key, raw, t)
            return Cached(parsed, t, false)
        } catch (e: Exception) {
            if (!OfflineLogic.isOffline(e) || old == null || at == null) throw e
            val parsed = runCatching { parse(old) }.getOrNull() ?: throw e
            return Cached(parsed, at, true)
        }
    }

    /** Remove every key starting with [prefix] (e.g. one feature's entries). */
    @Synchronized
    fun clearPrefix(prefix: String) {
        val d = load()
        d.keys().asSequence().toList().filter { it.startsWith(prefix) }.forEach { d.remove(it) }
        writeAtomic(file, d.toString())
    }

    @Synchronized
    fun clear() {
        data = JSONObject()
        file.delete()
    }

    private fun load(): JSONObject = data ?: (runCatching { if (file.exists()) JSONObject(file.readText()) else null }.getOrNull() ?: JSONObject()).also { data = it }

    companion object {
        const val MAX_KEYS = 120
        const val MAX_BYTES = 3_000_000
        const val MAX_VALUE = 600_000

        @Volatile private var instance: OfflineCache? = null

        /** The app's one cache: it writes its whole file, so two objects on it would undo each other's entries. */
        fun shared(ctx: android.content.Context): OfflineCache = instance ?: synchronized(this) {
            instance ?: OfflineCache(File(ctx.applicationContext.filesDir, "offline_cache.json")).also { instance = it }
        }
    }
}

/** What may never be cached on the phone: mail content (user rule), the E2E vault, credentials. */
object OfflineCacheRules {
    private val BLOCKED = listOf("mail", "vault", "token", "secret", "password")

    fun allowed(key: String): Boolean {
        val k = key.lowercase()
        return BLOCKED.none { k.startsWith(it) || k.contains("/$it") }
    }
}

/** The "as of 14:32 · offline" text of a cached read; [hm] is the local time of [Cached.asOf] ("14:32"). */
object AsOfLogic {
    /** Only stale data is marked; a fresh read needs no marker. */
    fun visible(stale: Boolean) = stale

    fun hm(asOf: Long, zone: java.time.ZoneId = java.time.ZoneId.systemDefault()): String =
        java.time.Instant.ofEpochMilli(asOf).atZone(zone).toLocalTime().let { "%02d:%02d".format(it.hour, it.minute) }
}
