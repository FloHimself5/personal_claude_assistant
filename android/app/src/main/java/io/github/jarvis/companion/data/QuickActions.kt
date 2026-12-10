package io.github.jarvis.companion.data

/** A chip under the orb. SEND posts [value] as a chat message, PREFILL puts it in the composer, TAB opens a tab. */
data class QuickAction(val label: String, val kind: Kind, val value: String) {
    enum class Kind { SEND, PREFILL, TAB }
}

/** Default chips; kept as data so a user-editable list can replace them later. */
object QuickActions {
    const val TAB_HOME = "home"
    const val TAB_TODAY = "today"

    val DEFAULT = listOf(
        QuickAction("Briefing", QuickAction.Kind.SEND, "/routine run briefing"),
        QuickAction("Lights", QuickAction.Kind.TAB, TAB_HOME),
        QuickAction("Leave by?", QuickAction.Kind.SEND, "When do I have to leave for my next appointment?"),
        QuickAction("Todos", QuickAction.Kind.SEND, "/todos"),
        QuickAction("Today", QuickAction.Kind.TAB, TAB_TODAY),
    )

    /** Chips that make sense with the server's features (Lights needs the smart-home API). */
    fun visible(all: List<QuickAction>, features: Map<String, Boolean>): List<QuickAction> = all.filter {
        when {
            it.kind == QuickAction.Kind.TAB && it.value == TAB_HOME -> features["home"] == true
            it.kind == QuickAction.Kind.TAB && it.value == TAB_TODAY -> features["today"] == true
            else -> true
        }
    }
}
