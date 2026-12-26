package io.github.jarvis.companion.data

import org.json.JSONArray
import org.json.JSONObject

/** One area of "Who sees what": [state] private | partly | shared | off; [others] = what the other person sees; [stored] = what lies on the computer. */
data class PrivacyArea(val key: String, val title: String, val state: String, val others: String, val stored: String)

/** `/household/privacy`: written by the server from its real settings, in the app's language. */
data class PrivacyPage(val partner: String?, val admin: String?, val youAreAdmin: Boolean, val notes: List<String>, val areas: List<PrivacyArea>)

object PrivacyParse {
    private fun JSONObject.text(key: String): String? = if (isNull(key)) null else optString(key).ifEmpty { null }

    fun page(o: JSONObject): PrivacyPage {
        val notes = o.optJSONArray("notes") ?: JSONArray()
        val areas = o.optJSONArray("areas") ?: JSONArray()
        return PrivacyPage(
            partner = o.text("partner"),
            admin = o.text("admin"),
            youAreAdmin = o.optBoolean("you_are_admin"),
            notes = (0 until notes.length()).map { notes.optString(it) },
            areas = (0 until areas.length()).mapNotNull { areas.optJSONObject(it) }.map {
                PrivacyArea(it.optString("key"), it.optString("title"), it.optString("state"), it.optString("others"), it.optString("stored"))
            },
        )
    }
}
