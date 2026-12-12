package io.github.jarvis.companion.notify

/**
 * What the unavoidable foreground notification of [EventService] looks like. Android requires one for any
 * long-lived connection without Google push; "quiet" makes it the least intrusive legal variant: a MIN channel
 * (no status-bar icon, collapsed at the bottom of the shade), no badge, hidden on the lock screen, title only.
 */
object ConnectionNotificationLogic {
    const val LOUD_CHANNEL = "connection"
    const val QUIET_CHANNEL = "connection_quiet"

    data class Spec(val channelId: String, val showBadge: Boolean, val secret: Boolean, val showText: Boolean, val showTime: Boolean)

    fun spec(quiet: Boolean) =
        if (quiet) Spec(QUIET_CHANNEL, showBadge = false, secret = true, showText = false, showTime = false)
        else Spec(LOUD_CHANNEL, showBadge = true, secret = false, showText = true, showTime = false)
}
