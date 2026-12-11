package io.github.jarvis.companion.data

import io.github.jarvis.companion.R

/**
 * A shortcut chip (Today tab). SEND posts the text as a chat message, PREFILL puts it in the composer, TOOL runs an Apps tool, SHEET opens a native sheet. The text is
 * [value] (commands such as `/todos`, or the tool id for TOOL) or, when [valueRes] is set, that localized prompt.
 */
data class QuickAction(val labelRes: Int, val kind: Kind, val value: String = "", val valueRes: Int = 0, val longSend: String = "") {
    /** SHEET opens the native sheet named [value]; [longSend] is sent to the chat on a long press (when set). */
    enum class Kind { SEND, PREFILL, TOOL, SHEET }

    fun text(s: Strings): String = if (valueRes != 0) s.get(valueRes) else value
}

/** Default chips; kept as data so a user-editable list can replace them later. Tab shortcuts are gone: the tab bar has them. */
object QuickActions {
    val DEFAULT = listOf(
        QuickAction(R.string.jt_qa_briefing, QuickAction.Kind.SHEET, "briefing", longSend = "/routine run briefing"),
        QuickAction(R.string.jt_qa_leave, QuickAction.Kind.SEND, valueRes = R.string.jt_qa_leave_prompt),
        QuickAction(0, QuickAction.Kind.TOOL, "todos"),
        // the launcher shortcut set (long-press the app icon): memo, photo, letter scan
        QuickAction(0, QuickAction.Kind.TOOL, "voice_memo"),
        QuickAction(0, QuickAction.Kind.TOOL, "photo"),
        QuickAction(0, QuickAction.Kind.TOOL, "paperwork"),
    )
}
