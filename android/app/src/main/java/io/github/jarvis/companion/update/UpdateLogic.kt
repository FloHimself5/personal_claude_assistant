package io.github.jarvis.companion.update

import org.json.JSONObject
import java.security.MessageDigest

/** What `GET /app/update` offers. [notes]: a short "what's new" by language ("en", "de"); older servers send none. */
data class UpdateInfo(
    val version: String, val versionCode: Int, val size: Long, val sha256: String, val notes: Map<String, String> = emptyMap(),
) {
    /** "What's new" in [lang], else in English, else null. */
    fun news(lang: String): String? = notes[lang] ?: notes["en"]
}

/** Pure rules of the self-update (testable without Android). */
object UpdateLogic {
    const val CHECK_EVERY_MS = 6 * 3_600_000L

    fun parse(o: JSONObject): UpdateInfo? {
        if (o.optBoolean("available", true).not() || !o.has("versionCode")) return null
        val n = o.optJSONObject("notes")
        val notes = listOf("en", "de").mapNotNull { k -> n?.optString(k)?.trim()?.takeIf { it.isNotEmpty() }?.let { k to it } }.toMap()
        return UpdateInfo(o.getString("version"), o.getInt("versionCode"), o.optLong("size", 0), o.optString("sha256"), notes)
    }

    fun isNewer(info: UpdateInfo?, currentCode: Int) = info != null && info.versionCode > currentCode

    fun checkDue(lastCheckMs: Long, nowMs: Long) = nowMs - lastCheckMs >= CHECK_EVERY_MS || nowMs < lastCheckMs

    /** "Later" hides the banner for that version for good; only a newer one shows it again. */
    fun hidden(laterCode: Int, info: UpdateInfo?) = info != null && info.versionCode <= laterCode

    /** What the QR code for another phone holds. The code stays behind the `#`: no server log sees it. */
    fun downloadLink(server: String, path: String, code: String) = server.trimEnd('/') + path + "#" + code

    fun sha256Matches(expected: String, actual: String) = expected.isNotBlank() && expected.equals(actual, ignoreCase = true)

    /** The new file is our package from the same signer(s); unknown signers never match. */
    fun sameApp(pkg: String?, signers: Set<String>, ownPkg: String, ownSigners: Set<String>) =
        pkg == ownPkg && ownSigners.isNotEmpty() && signers == ownSigners

    fun hex(digest: MessageDigest): String = digest.digest().joinToString("") { "%02x".format(it) }
}
