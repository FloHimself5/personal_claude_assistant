package io.github.jarvis.companion.data

import org.json.JSONObject
import java.io.File

/** A picture on top of the room that holds only light. [dayOpacity]: how strong it is on the day picture. */
data class RoomLayer(val image: String, val dayOpacity: Float)

/** A lamp of the room picture: a light or a plug, by its name in Jarvis. Below [standbyW] watts a plugged device counts as off. */
data class RoomLamp(val layer: RoomLayer, val plug: Boolean, val target: String, val name: String, val standbyW: Double? = null)

/** A room picture from `GET /home/rooms` (docs/app-api.md); [versions] = a tag per picture that changes with its file. */
data class HomeRoom(
    val id: String,
    val name: String,
    val width: Int,
    val height: Int,
    val dusk: String,
    val day: String?,
    val always: List<RoomLayer>,
    val lamps: List<RoomLamp>,
    val versions: Map<String, String>,
) {
    val pictures: List<String> get() = (listOfNotNull(dusk, day) + always.map { it.image } + lamps.map { it.layer.image }).distinct()

    /** The name a picture has on the phone: a new version is a new file. */
    fun fileName(picture: String) = "${id}_${versions[picture] ?: "0"}_$picture"
}

private val ROOM_ID = Regex("[a-z0-9][a-z0-9_-]{0,39}")
private val PICTURE = Regex("[A-Za-z0-9][A-Za-z0-9_-]{0,63}\\.(webp|png|jpg|jpeg)")
private val VERSION = Regex("[A-Za-z0-9]{1,64}")

/** The rooms that can be shown. The names become file names on the phone, so a room with an odd one is left out. */
fun parseRooms(o: JSONObject): List<HomeRoom> {
    val a = o.optJSONArray("rooms") ?: return emptyList()
    return (0 until a.length()).mapNotNull { i -> a.optJSONObject(i)?.let { runCatching { parseRoom(it) }.getOrNull() } }
}

private fun parseRoom(o: JSONObject): HomeRoom? {
    fun layer(l: JSONObject) = RoomLayer(l.getString("image"), l.optDouble("day_opacity", 0.4).toFloat().coerceIn(0f, 1f))
    fun <T> list(key: String, f: (JSONObject) -> T): List<T> = o.optJSONArray(key)?.let { a -> (0 until a.length()).map { f(a.getJSONObject(it)) } }.orEmpty()
    val tags = o.optJSONObject("versions") ?: JSONObject()
    val room = HomeRoom(
        id = o.getString("id"),
        name = o.getString("name"),
        width = o.optInt("width", 1500),
        height = o.optInt("height", 1240),
        dusk = o.getString("dusk"),
        day = if (o.isNull("day")) null else o.getString("day"),
        always = list("always", ::layer),
        lamps = list("lamps") { l ->
            val target = l.getString("target")
            RoomLamp(
                layer(l), plug = l.optString("kind") == "plug", target = target, name = l.optString("name").ifEmpty { target },
                standbyW = if (l.isNull("standby_w")) null else l.optDouble("standby_w").takeIf { it > 0 },
            )
        },
        versions = tags.keys().asSequence().associateWith { tags.optString(it) }.filterValues { VERSION.matches(it) },
    )
    val ok = ROOM_ID.matches(room.id) && room.pictures.all(PICTURE::matches) && room.width in 100..6000 && room.height in 100..6000
    return room.takeIf { ok }
}

/** The light a lamp of the picture means: a room, zone, group or alias ([group]) or a single lamp. */
data class RoomLight(val group: Boolean, val id: String, val on: Boolean, val brightness: Int?, val color: Boolean = false, val glide: HomeGlide? = null)

/** What a lamp of the picture shows. [level] 0..1 = how bright; [standby] = the plug is on but its device is off. */
data class LampState(
    val reachable: Boolean = false,
    val on: Boolean = false,
    val level: Float = 0f,
    val critical: Boolean = false,
    val standby: Boolean = false,
    val light: RoomLight? = null,
    val plug: String? = null,
)

/** The room picture's rules, the same as on the kiosk (`kiosk/web/room.js`): change both together. */
object RoomLogic {
    private fun norm(s: String) = s.trim().lowercase().replace(Regex("\\s+"), " ")

    fun findLight(home: HomeState?, name: String): RoomLight? {
        val want = norm(name)
        val groups = home?.groups ?: return null
        groups.firstOrNull { it.groupedLight.isNotEmpty() && norm(it.name) == want }?.let { return RoomLight(true, it.groupedLight, it.on, it.brightness, it.lights.any { l -> l.color }, it.glide) }
        val single = groups.flatMap { it.lights } + home.otherLights
        return single.firstOrNull { it.id.isNotEmpty() && norm(it.name) == want }?.let { RoomLight(false, it.id, it.on, it.brightness, it.color, it.glide) }
    }

    /** [home] / [plugs] are null when their state is not known; [starting] = plugs whose device was just switched on. */
    fun lampState(lamp: RoomLamp, home: HomeState?, plugs: List<Plug>?, starting: Set<String> = emptySet()): LampState {
        if (lamp.plug) {
            val p = plugs?.firstOrNull { norm(it.name) == norm(lamp.target) } ?: return LampState()
            val starts = p.name in starting
            val on = p.reachable && (p.on || starts)
            val standby = on && !starts && lamp.standbyW != null && p.powerW != null && p.powerW < lamp.standbyW
            val lit = on && !standby
            return LampState(p.reachable, lit, if (lit) 1f else 0f, p.critical, standby, plug = p.name)
        }
        val l = findLight(home, lamp.target) ?: return LampState()
        val part = l.brightness?.let { 0.4f + 0.6f * it.coerceIn(0, 100) / 100f } ?: 1f
        return LampState(true, l.on, if (l.on) part else 0f, light = l)
    }

    fun opacity(layer: RoomLayer, level: Float, day: Boolean): Float = level * if (day) layer.dayOpacity else 1f

    /** Something in the room is on that "Room off" would switch off (critical plugs keep their state). */
    fun anyOn(states: List<LampState>) = states.any { it.on && !it.critical }

    /** The lamps "Room off" / "Room on" switches, by index. */
    fun allTargets(states: List<LampState>, on: Boolean): List<Int> = states.indices.filter { states[it].reachable && !states[it].critical && states[it].on != on }

    /** Switches per row: four names do not fit next to each other on a phone, nor three in a large font. */
    fun columns(lamps: Int, fontScale: Float): Int = when {
        lamps <= 1 -> 1
        fontScale > 1.3f || lamps == 2 || lamps == 4 -> 2
        else -> 3
    }
}

/**
 * Where a lamp's picture glows, as a coarse grid of 0..1 (1 = its brightest places). A tap on the room picture means the
 * lamp that glows most at that place, whether it is on or off, so the pictures need no extra positions.
 */
class GlowMap private constructor(private val cells: FloatArray) {
    /** How much a tap on cell ([cx], [cy]) means this lamp; the cells around count too, a fingertip covers several. */
    private fun at(cx: Int, cy: Int): Float {
        var best = 0f
        for (y in (cy - REACH).coerceAtLeast(0)..(cy + REACH).coerceAtMost(ROWS - 1)) for (x in (cx - REACH).coerceAtLeast(0)..(cx + REACH).coerceAtMost(COLS - 1)) {
            val far = kotlin.math.hypot((x - cx).toFloat(), (y - cy).toFloat())
            best = maxOf(best, cells[y * COLS + x] * (1 - 0.15f * far))
        }
        return best
    }

    companion object {
        const val COLS = 48
        const val ROWS = 40
        private const val REACH = 2
        private const val ENOUGH = 0.35f
        private const val PEAK = 6 // cells that make "its brightest places": one hot pixel does not set the scale

        /** From a picture of [w] x [h]; [row] fills a line of ARGB pixels. */
        fun of(w: Int, h: Int, row: (y: Int, into: IntArray) -> Unit): GlowMap {
            val sum = FloatArray(COLS * ROWS)
            val n = IntArray(COLS * ROWS)
            val line = IntArray(w)
            for (y in 0 until h step 2) {
                row(y, line)
                val r = y * ROWS / h
                for (x in 0 until w step 2) {
                    val p = line[x]
                    val i = r * COLS + x * COLS / w
                    sum[i] += maxOf(p shr 16 and 255, p shr 8 and 255, p and 255) * (p ushr 24) / 255f
                    n[i]++
                }
            }
            for (i in sum.indices) if (n[i] > 0) sum[i] /= n[i]
            val peak = sum.sortedArrayDescending().take(PEAK).average().toFloat()
            return GlowMap(if (peak <= 0f) sum else FloatArray(sum.size) { (sum[it] / peak).coerceAtMost(1f) })
        }

        /** The lamp meant by a tap at [fx], [fy] (0..1 of the picture), or null where none glows. */
        fun hit(maps: List<GlowMap?>, fx: Float, fy: Float): Int? {
            if (fx !in 0f..1f || fy !in 0f..1f) return null
            val x = (fx * COLS).toInt().coerceAtMost(COLS - 1)
            val y = (fy * ROWS).toInt().coerceAtMost(ROWS - 1)
            return maps.indices.maxByOrNull { maps[it]?.at(x, y) ?: 0f }?.takeIf { (maps[it]?.at(x, y) ?: 0f) >= ENOUGH }
        }
    }
}

/** The room pictures on the phone (app-private): Home shows the room without a connection. */
class RoomPictureStore(private val dir: File) {
    fun get(room: HomeRoom, picture: String): ByteArray? = runCatching { File(dir, room.fileName(picture)).takeIf { it.isFile }?.readBytes() }.getOrNull()

    fun put(room: HomeRoom, picture: String, bytes: ByteArray) {
        runCatching {
            dir.mkdirs()
            val tmp = File(dir, room.fileName(picture) + ".tmp")
            tmp.writeBytes(bytes)
            if (!tmp.renameTo(File(dir, room.fileName(picture)))) tmp.delete()
        }
    }

    fun has(room: HomeRoom, picture: String) = File(dir, room.fileName(picture)).isFile

    /** Removes what no room of [rooms] shows any more (old versions, rooms taken away). */
    fun prune(rooms: List<HomeRoom>) {
        val keep = rooms.flatMap { r -> r.pictures.map(r::fileName) }.toSet()
        dir.listFiles()?.filter { it.name !in keep }?.forEach { it.delete() }
    }

    fun clear() {
        dir.deleteRecursively()
    }
}
