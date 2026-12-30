package io.github.jarvis.companion.data

import org.json.JSONArray
import org.json.JSONObject

/** Hue state from `GET /api/v1/home` (docs/app-api.md). */
data class HomeLight(
    val id: String,
    val name: String,
    val on: Boolean,
    val brightness: Int?,
    val dimmable: Boolean,
    val color: Boolean,
    val colorTemperature: Boolean,
    val glide: HomeGlide? = null,
)

data class HomeScene(val id: String, val name: String, val active: Boolean)

data class HomeGroup(
    val id: String,
    val kind: String,
    val name: String,
    val groupedLight: String,
    val on: Boolean,
    val brightness: Int?,
    val lights: List<HomeLight>,
    val scenes: List<HomeScene>,
    val glide: HomeGlide? = null,
)

/** A smart plug (`plugs` in `GET /home`, once a plug backend exists); [watts] is the current power draw. */
data class HomePlug(val id: String, val name: String, val on: Boolean, val watts: Int?)

data class HomeState(
    val groups: List<HomeGroup>,
    val otherLights: List<HomeLight>,
    val allGroupedLight: String?,
    val anyOn: Boolean,
    val plugs: List<HomePlug> = emptyList(),
    /** The light mode "Colour glide"; null = the server does not have it. */
    val glides: GlideChoices? = null,
)

/** A color button: `value` is what the server understands (`color`), `argb` the swatch. */
data class ColorPreset(val label: String, val value: String, val argb: Long, val needsColor: Boolean)

object HomeModel {
    val PRESETS = listOf(
        ColorPreset("Warm", "warm", 0xFFFFC58AL, false),
        ColorPreset("Neutral", "neutral", 0xFFFFF1DCL, false),
        ColorPreset("Cold", "cold", 0xFFDDE8FFL, false),
        ColorPreset("Red", "red", 0xFFE53935L, true),
        ColorPreset("Orange", "orange", 0xFFFB8C00L, true),
        ColorPreset("Yellow", "yellow", 0xFFFDD835L, true),
        ColorPreset("Green", "green", 0xFF43A047L, true),
        ColorPreset("Blue", "blue", 0xFF1E88E5L, true),
        ColorPreset("Purple", "purple", 0xFF8E24AAL, true),
        ColorPreset("Pink", "pink", 0xFFEC407AL, true),
    )

    /** Presets a light can show (white-only lamps get the white tones, plain dimmers none). */
    fun presetsFor(light: HomeLight): List<ColorPreset> = when {
        light.color -> PRESETS
        light.colorTemperature -> PRESETS.filter { !it.needsColor }
        else -> emptyList()
    }

    /** Local (optimistic) update while the request runs; the server's reply replaces it. */
    fun setLight(state: HomeState, id: String, on: Boolean? = null, brightness: Int? = null): HomeState {
        fun upd(l: HomeLight): HomeLight {
            if (l.id != id) return l
            val b = brightness ?: l.brightness
            val o = when {
                brightness != null -> brightness > 0
                on != null -> on
                else -> l.on
            }
            return l.copy(on = o, brightness = b)
        }
        val groups = state.groups.map { g ->
            val lights = g.lights.map(::upd)
            g.copy(lights = lights, on = if (lights != g.lights) lights.any { it.on } else g.on)
        }
        val other = state.otherLights.map(::upd)
        return state.copy(groups = groups, otherLights = other, anyOn = anyOn(groups, other))
    }

    fun setGroup(state: HomeState, groupedLight: String, on: Boolean? = null, brightness: Int? = null): HomeState {
        val all = groupedLight == state.allGroupedLight
        val o = brightness?.let { it > 0 } ?: on
        val groups = state.groups.map { g ->
            if (!all && g.groupedLight != groupedLight) return@map g
            g.copy(
                on = o ?: g.on,
                brightness = brightness ?: g.brightness,
                lights = g.lights.map { l -> l.copy(on = o ?: l.on, brightness = brightness ?: l.brightness) },
            )
        }
        val other = if (all) state.otherLights.map { it.copy(on = o ?: it.on) } else state.otherLights
        return state.copy(groups = groups, otherLights = other, anyOn = anyOn(groups, other))
    }

    private fun anyOn(groups: List<HomeGroup>, other: List<HomeLight>) =
        groups.any { g -> g.on || g.lights.any { it.on } } || other.any { it.on }
}

private fun JSONObject.str(key: String) = if (isNull(key)) "" else optString(key, "")

private fun JSONObject.optIntOrNull(key: String): Int? = if (!has(key) || isNull(key)) null else optInt(key)

private inline fun <T> JSONArray?.objs(f: (JSONObject) -> T): List<T> =
    if (this == null) emptyList() else (0 until length()).mapNotNull { optJSONObject(it)?.let(f) }

private fun parseLight(o: JSONObject) = HomeLight(
    id = o.str("id"),
    name = o.str("name"),
    on = o.optBoolean("on"),
    brightness = o.optIntOrNull("brightness"),
    dimmable = o.optBoolean("dimmable", true),
    color = o.optBoolean("color"),
    colorTemperature = o.optBoolean("color_temperature"),
    glide = parseGlide(o.optJSONObject("glide")),
)

fun parseHome(o: JSONObject): HomeState = HomeState(
    groups = o.optJSONArray("groups").objs { g ->
        HomeGroup(
            id = g.str("id"),
            kind = g.str("kind"),
            name = g.str("name"),
            groupedLight = g.str("grouped_light"),
            on = g.optBoolean("on"),
            brightness = g.optIntOrNull("brightness"),
            lights = g.optJSONArray("lights").objs(::parseLight),
            scenes = g.optJSONArray("scenes").objs { s -> HomeScene(s.str("id"), s.str("name"), s.optBoolean("active")) },
            glide = parseGlide(g.optJSONObject("glide")),
        )
    },
    otherLights = o.optJSONArray("other_lights").objs(::parseLight),
    allGroupedLight = o.optJSONObject("all")?.str("grouped_light")?.ifEmpty { null },
    anyOn = o.optBoolean("any_on"),
    plugs = o.optJSONArray("plugs").objs { p -> HomePlug(p.str("id"), p.str("name"), p.optBoolean("on"), p.optIntOrNull("watts")) },
    glides = parseGlideChoices(o.optJSONObject("glide")),
)
