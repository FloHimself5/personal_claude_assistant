package io.github.jarvis.companion.notify

import kotlinx.coroutines.flow.MutableSharedFlow

/** Process-wide events from the background event stream for the UI layer. */
object AppEvents {
    /** The server has a rebuilt APK (`app_update`): run the update check right away. */
    val appUpdate = MutableSharedFlow<Unit>(extraBufferCapacity = 1)
}
