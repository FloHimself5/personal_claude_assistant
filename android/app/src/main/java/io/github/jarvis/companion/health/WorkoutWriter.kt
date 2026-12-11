package io.github.jarvis.companion.health

import android.content.Context
import io.github.jarvis.companion.data.WoSummary

/** Writes a finished workout to Health Connect (phase 3); a no-op until the user grants the write permission. */
object WorkoutWriter {
    suspend fun write(ctx: Context, w: WoSummary) {
        // filled in with the Health Connect write (phase 3)
    }
}
