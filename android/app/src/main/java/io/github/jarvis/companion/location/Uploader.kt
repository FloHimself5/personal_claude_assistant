package io.github.jarvis.companion.location

import android.content.Context
import android.util.Log
import io.github.jarvis.companion.data.Api
import io.github.jarvis.companion.data.ApiException
import io.github.jarvis.companion.data.TokenStore
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock

/** Uploads queued OwnTracks messages, oldest first, and refreshes the zone list now and then. */
object Uploader {
    private const val TAG = "JarvisLocation"
    /** Stay well below the server's per-device rate limit (120/min) in one flush. */
    private const val PER_FLUSH = 60
    private const val ZONES_EVERY_MS = 6 * 3600_000L
    private val lock = Mutex()

    sealed interface Result {
        data object Done : Result
        /** More is queued than one flush may send; flush again in about a minute. */
        data object More : Result
        data class Failed(val message: String, val permanent: Boolean) : Result
    }

    fun api(context: Context): Api? {
        val store = TokenStore(context)
        val token = store.token ?: return null
        return Api(store.baseUrl ?: return null, token)
    }

    suspend fun flush(context: Context): Result = lock.withLock {
        val settings = LocationSettings.get(context)
        val api = api(context) ?: return Result.Failed("not paired", permanent = true)
        val queue = settings.queue
        var sent = 0
        try {
            while (queue.size > 0) {
                if (sent >= PER_FLUSH) {
                    settings.uploaded(null)
                    return Result.More
                }
                val line = queue.peek(1).first()
                try {
                    api.postLocation(line)
                } catch (e: ApiException) {
                    if (e.code != 400) throw e
                    Log.w(TAG, "server rejected a queued message; dropping it")
                }
                queue.drop(1)
                sent++
                settings.queueChanged()
            }
            settings.uploaded(null)
            if (System.currentTimeMillis() - settings.zonesFetchedMs > ZONES_EVERY_MS) refreshZones(context)
            return Result.Done
        } catch (e: Exception) {
            val msg = when {
                e is ApiException && e.code == 404 -> "location is disabled on the server"
                e is ApiException && (e.code == 401 || e.code == 403) -> "device not authorized; pair again"
                else -> e.message ?: e.toString()
            }
            settings.uploaded(msg)
            return Result.Failed(msg, permanent = e is ApiException && e.code in setOf(401, 403))
        }
    }

    /** Fetches the server's saved places for in-app geofencing; false when it failed. */
    suspend fun refreshZones(context: Context): Boolean {
        val api = api(context) ?: return false
        return try {
            val (zones, _) = api.zones()
            LocationSettings.get(context).setZones(zones)
            LocationController.apply(context) // re-register the zone alerts
            true
        } catch (e: Exception) {
            Log.i(TAG, "zone refresh failed: ${e.message}")
            false
        }
    }
}
