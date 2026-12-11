package io.github.jarvis.companion.update

import org.json.JSONObject
import java.security.MessageDigest

/** What `GET /app/update` offers. */
data class UpdateInfo(val version: String, val versionCode: Int, val size: Long, val sha256: String)

/** Pure rules of the self-update (testable without Android). */
object UpdateLogic {
    const val CHECK_EVERY_MS = 6 * 3_600_000L
    const val SNOOZE_MS = 24 * 3_600_000L

    fun parse(o: JSONObject): UpdateInfo? {
        if (o.optBoolean("available", true).not() || !o.has("versionCode")) return null
        return UpdateInfo(o.getString("version"), o.getInt("versionCode"), o.optLong("size", 0), o.optString("sha256"))
    }

    fun isNewer(info: UpdateInfo?, currentCode: Int) = info != null && info.versionCode > currentCode

    fun checkDue(lastCheckMs: Long, nowMs: Long) = nowMs - lastCheckMs >= CHECK_EVERY_MS || nowMs < lastCheckMs

    fun snoozed(snoozeUntilMs: Long, nowMs: Long) = nowMs < snoozeUntilMs

    fun sha256Matches(expected: String, actual: String) = expected.isNotBlank() && expected.equals(actual, ignoreCase = true)

    fun hex(digest: MessageDigest): String = digest.digest().joinToString("") { "%02x".format(it) }
}
