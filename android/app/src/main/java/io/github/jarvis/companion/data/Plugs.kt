package io.github.jarvis.companion.data

import org.json.JSONObject

/** One smart plug (`GET /plugs`). [powerW] is null when unknown. */
data class Plug(
    val name: String,
    val critical: Boolean,
    val reachable: Boolean,
    val on: Boolean,
    val powerW: Double?,
    val error: String? = null,
)

fun parsePlug(o: JSONObject) = Plug(
    name = o.getString("name"),
    critical = o.optBoolean("critical"),
    reachable = o.optBoolean("reachable", true),
    on = o.optBoolean("on"),
    powerW = if (!o.has("power_w") || o.isNull("power_w")) null else o.optDouble("power_w"),
    error = o.optString("error").ifEmpty { null },
)

fun parsePlugs(o: JSONObject): List<Plug> {
    val a = o.optJSONArray("plugs") ?: return emptyList()
    return (0 until a.length()).map { parsePlug(a.getJSONObject(it)) }
}

/** Server calls the plugs section needs; [Api] implements it. */
interface PlugsApi {
    suspend fun plugs(): List<Plug>
    suspend fun setPlug(name: String, on: Boolean, confirm: Boolean = false): Plug
    suspend fun plugsAllOff(): List<Plug>
}

object PlugModel {
    fun set(plugs: List<Plug>, name: String, on: Boolean): List<Plug> =
        plugs.map { if (it.name == name && it.reachable) it.copy(on = on) else it }

    /** "All off": every non-critical plug off (critical ones stay on). */
    fun allOff(plugs: List<Plug>): List<Plug> =
        plugs.map { if (!it.critical && it.reachable) it.copy(on = false) else it }

    fun replace(plugs: List<Plug>, new: Plug): List<Plug> = plugs.map { if (it.name == new.name) new else it }

    fun anyOn(plugs: List<Plug>) = plugs.any { it.on && !it.critical }

    /** "12 W" for a plug that is on and reports power. */
    fun powerLabel(p: Plug): String? = p.powerW?.takeIf { p.on && p.reachable }?.let { "${Math.round(it)} W" }
}
