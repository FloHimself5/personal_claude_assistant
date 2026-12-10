package io.github.jarvis.companion.health

/** Why a health sync ended the way it did (pure; shown in Status → Health and logged). */
enum class SyncStatus { OK, UNAVAILABLE, NO_PERMISSIONS, NO_RECORDS, HTTP_ERROR, EXCEPTION }

/**
 * Outcome of one sync / backfill step: counts per type read from Health Connect and uploaded, or the
 * precise reason it didn't upload. Counts only, never values.
 */
data class SyncReport(
    val status: SyncStatus,
    val read: Map<String, Int> = emptyMap(),
    val uploaded: Map<String, Int> = emptyMap(),
    val missing: List<String> = emptyList(),
    val httpCode: Int? = null,
    val detail: String? = null,
) {
    val ok get() = status == SyncStatus.OK || status == SyncStatus.NO_RECORDS

    fun summary(): String = when (status) {
        SyncStatus.OK -> "uploaded " + counts(uploaded) + (if (missing.isNotEmpty()) " · no access: ${missing.joinToString()}" else "")
        SyncStatus.NO_RECORDS -> "no records in range" + (if (missing.isNotEmpty()) " · no access: ${missing.joinToString()}" else "")
        SyncStatus.UNAVAILABLE -> "Health Connect unavailable"
        SyncStatus.NO_PERMISSIONS -> "permissions missing: " + missing.joinToString().ifEmpty { "all" }
        SyncStatus.HTTP_ERROR -> "upload failed: HTTP $httpCode" + (detail?.let { " ($it)" } ?: "") +
            (if (read.values.any { it > 0 }) " · read " + counts(read) else "")
        SyncStatus.EXCEPTION -> "error: ${detail ?: "unknown"}" + (if (read.values.any { it > 0 }) " · read " + counts(read) else "")
    }

    companion object {
        /** "android.permission.health.READ_HEART_RATE" → "HEART_RATE". */
        fun shortName(permission: String): String = permission.substringAfterLast('.').removePrefix("READ_")

        fun counts(m: Map<String, Int>): String =
            m.filterValues { it > 0 }.entries.joinToString(", ") { "${it.value} ${it.key}" }.ifEmpty { "nothing" }

        /** Sum per-type counts of several steps (chunks / batches). */
        fun add(a: Map<String, Int>, b: Map<String, Int>): Map<String, Int> =
            (a.keys + b.keys).associateWith { (a[it] ?: 0) + (b[it] ?: 0) }
    }
}
