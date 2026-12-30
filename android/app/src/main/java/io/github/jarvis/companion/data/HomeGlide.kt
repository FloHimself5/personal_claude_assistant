package io.github.jarvis.companion.data

import org.json.JSONArray
import org.json.JSONObject

/** The light mode "Colour glide" of a lamp or group, by the ids of its palette and speed (`glide` in `GET /home`). */
data class HomeGlide(val palette: String, val speed: String)

data class GlidePalette(val id: String, val en: String, val de: String, val colors: List<Long>) {
    fun name(language: String) = if (language == "de") de else en
}

data class GlideSpeed(val id: String, val en: String, val de: String) {
    fun name(language: String) = if (language == "de") de else en
}

/** What there is to choose from; the server has the list. */
data class GlideChoices(val palettes: List<GlidePalette>, val speeds: List<GlideSpeed>, val default: HomeGlide) {
    fun paletteName(g: HomeGlide, language: String) = palettes.firstOrNull { it.id == g.palette }?.name(language) ?: g.palette
}

/** A lamp or a group as the server addresses it. */
data class GlideTarget(val type: String, val id: String)

/** What the sheet is about: [targets] start and end together. */
data class GlideSubject(val name: String, val targets: List<GlideTarget>, val now: HomeGlide?)

object GlideLogic {
    fun of(l: HomeLight): GlideSubject? = if (l.color) GlideSubject(l.name, listOf(GlideTarget("light", l.id)), l.glide) else null

    fun of(g: HomeGroup): GlideSubject? =
        if (g.lights.any { it.color }) GlideSubject(g.name, listOf(GlideTarget("grouped_light", g.groupedLight)), g.glide) else null

    /** The lamps of a room picture that can show colours, as one. */
    fun of(room: String, lamps: List<LampState>): GlideSubject? {
        val lights = lamps.mapNotNull { it.light }.filter { it.color }.distinctBy { it.id }
        if (lights.isEmpty()) return null
        return GlideSubject(room, lights.map { GlideTarget(if (it.group) "grouped_light" else "light", it.id) }, lights.firstNotNullOfOrNull { it.glide })
    }

    /** [choice] null = end the mode. */
    fun body(targets: List<GlideTarget>, choice: HomeGlide?): JSONObject {
        val first = targets.first()
        val o = JSONObject().put("action", "glide").put("type", first.type).put("id", first.id).put("on", choice != null)
        if (targets.size > 1) o.put("with", JSONArray(targets.drop(1).map { JSONObject().put("type", it.type).put("id", it.id) }))
        choice?.let { o.put("palette", it.palette).put("speed", it.speed) }
        return o
    }
}

fun parseGlide(o: JSONObject?): HomeGlide? = o?.optString("palette")?.ifEmpty { null }?.let { HomeGlide(it, o.optString("speed")) }

/** Null from a server without the mode. */
fun parseGlideChoices(o: JSONObject?): GlideChoices? {
    fun <T> list(key: String, f: (JSONObject) -> T): List<T> = o?.optJSONArray(key)?.let { a -> (0 until a.length()).mapNotNull { a.optJSONObject(it)?.let(f) } }.orEmpty()
    fun name(x: JSONObject, language: String) = x.optJSONObject("name")?.optString(language).orEmpty().ifEmpty { x.optString("id") }
    val palettes = list("palettes") { p ->
        val c = p.optJSONArray("colors")
        val colors = (0 until (c?.length() ?: 0)).mapNotNull { c!!.optString(it).removePrefix("#").toLongOrNull(16) }.map { 0xFF000000L or it }
        GlidePalette(p.optString("id"), name(p, "en"), name(p, "de"), colors)
    }
    val speeds = list("speeds") { s -> GlideSpeed(s.optString("id"), name(s, "en"), name(s, "de")) }
    if (palettes.isEmpty() || speeds.isEmpty()) return null
    return GlideChoices(palettes, speeds, parseGlide(o?.optJSONObject("default")) ?: HomeGlide(palettes[0].id, speeds[0].id))
}
