package io.github.jarvis.companion.data

import io.github.jarvis.companion.R
import org.json.JSONObject

/** One activity line of a sub-agent job (`log` entry of `GET /jobs`). */
data class JobActivity(val at: Double, val text: String)

/**
 * Live state of a delegated sub-agent job (`GET /jobs`, SSE `job.updated` / `job.finished`).
 * [receivedAt]: device clock (ms) when [elapsed] was reported, so the timer can tick locally.
 */
data class LiveJob(
    val id: String,
    val agent: String,
    val mode: String,
    val title: String,
    val status: String,
    val elapsed: Long,
    val turns: Int,
    val toolCalls: Int,
    val activity: String,
    val text: String,
    val note: String,
    val log: List<JobActivity>,
    val receivedAt: Long = 0L,
    /** After a restart: "resumed", "rerun", "requeued", "interrupted" (Retry / Drop card), "dropped"; else "". */
    val recovery: String = "",
) {
    val active get() = status in ACTIVE
    val needsYou get() = status == "waiting"
    val done get() = status == "done"
    val interrupted get() = status == "interrupted"
    /** Running again after a restart (continued or started over). */
    val resumed get() = active && recovery in RESUMED
    val label get() = if (mode.isBlank()) agent else "$agent · $mode"

    /** Seconds since the run started, ticking locally while active. */
    fun elapsedAt(nowMs: Long): Long = if (active) elapsed + ((nowMs - receivedAt) / 1000).coerceAtLeast(0) else elapsed

    companion object {
        val ACTIVE = setOf("queued", "running", "waiting")
        val RESUMED = setOf("resumed", "rerun")
    }
}

private fun JSONObject.s(key: String) = if (isNull(key)) "" else optString(key, "")

fun parseJob(o: JSONObject, receivedAt: Long = 0L): LiveJob {
    val arr = o.optJSONArray("log")
    val log = (0 until (arr?.length() ?: 0)).mapNotNull { i ->
        arr!!.optJSONObject(i)?.let { JobActivity(it.optDouble("at", 0.0), it.s("text")) }
    }
    return LiveJob(
        id = o.s("id"),
        agent = o.s("agent"),
        mode = o.s("mode"),
        title = o.s("title"),
        status = o.s("status"),
        elapsed = o.optLong("elapsed", 0),
        turns = o.optInt("turns", 0),
        toolCalls = o.optInt("tool_calls", 0),
        activity = o.s("activity"),
        text = o.s("text"),
        note = o.s("note"),
        log = log,
        receivedAt = receivedAt,
        recovery = o.s("recovery"),
    )
}

fun parseJobs(o: JSONObject, receivedAt: Long = 0L): List<LiveJob> {
    val arr = o.optJSONArray("jobs") ?: return emptyList()
    return (0 until arr.length()).mapNotNull { arr.optJSONObject(it)?.let { j -> parseJob(j, receivedAt) } }
}

/** Pure rules for the agents strip (unit-tested). */
object Jobs {
    /** How long a finished job stays in the strip (green ✓) before it disappears. */
    const val FINISHED_SHOW_MS = 5_000L
    /** Background: an ongoing notification only for jobs running longer than this. */
    const val ONGOING_AFTER_S = 30L
    private val SEARCH = listOf("web search", "searching", "finding")

    /** Strip after a `job.updated` / `job.finished` event: replace by id, keep order (new ones last). */
    fun apply(current: List<LiveJob>, job: LiveJob): List<LiveJob> {
        val i = current.indexOfFirst { it.id == job.id }
        if (i < 0) return if (job.active || job.done || job.interrupted) current + job else current
        return current.toMutableList().also { it[i] = job }
    }

    /** Strip from a fresh `GET /jobs` list: active jobs only (finished ones already showed their result). */
    fun fromList(list: List<LiveJob>): List<LiveJob> = list.filter { it.active }

    fun clock(seconds: Long): String {
        val s = seconds.coerceAtLeast(0)
        return if (s >= 3600) "%d:%02d:%02d".format(s / 3600, s % 3600 / 60, s % 60) else "%d:%02d".format(s / 60, s % 60)
    }

    /** Short state word for a job ("searching", "needs you", "done"). */
    fun state(job: LiveJob, s: Strings): String = when {
        job.needsYou -> s.get(R.string.ui_job_needs_you)
        job.status == "queued" -> s.get(R.string.ui_job_queued)
        job.done -> s.get(R.string.ui_job_done)
        job.interrupted -> s.get(R.string.ui_job_interrupted)
        !job.active -> job.status
        job.resumed && job.activity.isBlank() -> s.get(R.string.ui_job_resumed)
        SEARCH.any { job.activity.startsWith(it) } -> s.get(R.string.ui_job_searching)
        else -> job.activity.substringBefore(' ').trimEnd(':').ifBlank { s.get(R.string.ui_job_working) }
    }

    /** Ongoing notification line: "jobhunt · searching · 2:10". */
    fun ongoingText(job: LiveJob, nowMs: Long, s: Strings): String = "${job.agent} · ${state(job, s)} · ${clock(job.elapsedAt(nowMs))}"

    fun wantsOngoing(job: LiveJob, nowMs: Long): Boolean = job.active && job.elapsedAt(nowMs) > ONGOING_AFTER_S

    /** The chat prefix job messages carry (`[agent · id] `), to find a job's approval card. */
    fun prefix(job: LiveJob) = "[${job.agent} · ${job.id}]"
}
