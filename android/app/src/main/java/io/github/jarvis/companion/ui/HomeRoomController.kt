package io.github.jarvis.companion.ui

import android.graphics.Bitmap
import android.graphics.ImageDecoder
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.asImageBitmap
import io.github.jarvis.companion.data.Api
import io.github.jarvis.companion.data.ApiException
import io.github.jarvis.companion.data.GlowMap
import io.github.jarvis.companion.data.HomeRoom
import io.github.jarvis.companion.data.LampState
import io.github.jarvis.companion.data.OfflineCache
import io.github.jarvis.companion.data.RoomLogic
import io.github.jarvis.companion.data.RoomPictureStore
import io.github.jarvis.companion.data.parseRooms
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.json.JSONObject
import java.nio.ByteBuffer

/** A decoded picture and, for a lamp, where it glows. */
class RoomArt(val image: ImageBitmap?, val glow: GlowMap?)

/** [art] = the pictures of the room [shown], by name; null while they load, [failed] when they cannot be had. */
data class RoomUi(
    val rooms: List<HomeRoom> = emptyList(),
    val shown: String? = null,
    val art: Map<String, RoomArt>? = null,
    val failed: Boolean = false,
) {
    val room: HomeRoom? get() = rooms.firstOrNull { it.id == shown } ?: rooms.firstOrNull()
}

/**
 * The room picture of the Home tab. Description and pictures are kept on the phone, so the room is there at once and
 * without a connection. Lamps are switched through [home] and [plugs], whose state the picture shows.
 */
class HomeRoomController(
    private val scope: CoroutineScope,
    private val api: () -> Api?,
    private val home: HomeController,
    private val plugs: PlugsController,
    private val cache: OfflineCache,
    private val store: RoomPictureStore,
    private val decode: (bytes: ByteArray, lamp: Boolean) -> RoomArt = ::decodeRoomPicture,
    private val keepMs: Long = 60_000,
) {
    private val _state = MutableStateFlow(RoomUi())
    val state: StateFlow<RoomUi> = _state
    private var loading: Job? = null
    private var drawing: Job? = null
    private var leaving: Job? = null

    /** The page is there: the saved room at once, then the server's. */
    fun open() {
        leaving?.cancel()
        if (_state.value.rooms.isEmpty()) cache.getJson(KEY)?.let { show(parseRooms(it)) } else draw()
        load()
    }

    /** The page is gone: the decoded pictures are large, so they go too if nobody comes back soon. */
    fun close() {
        leaving?.cancel()
        leaving = scope.launch {
            delay(keepMs)
            drawing?.cancel()
            _state.update { it.copy(art = null) }
        }
    }

    /** The devices' state now, without a spinner. */
    fun look() {
        home.refresh(force = true, quiet = true)
        plugs.refresh()
    }

    fun load() {
        val a = api() ?: return
        if (loading?.isActive == true) return
        loading = scope.launch {
            val rooms = try {
                val raw = a.homeRooms()
                parseRooms(JSONObject(raw)).also { cache.put(KEY, raw) }
            } catch (e: CancellationException) {
                throw e
            } catch (e: ApiException) {
                if (e.code != 404) return@launch
                cache.clearPrefix(KEY) // an older server: no rooms
                emptyList()
            } catch (_: Exception) {
                return@launch // no connection: the saved room stays
            }
            show(rooms)
            drawing?.join()
            try {
                withContext(Dispatchers.IO) {
                    store.prune(rooms)
                    // the other rooms' pictures too: next time may be without a connection
                    for (r in rooms) for (p in r.pictures) if (!store.has(r, p)) store.put(r, p, a.homeRoomPicture(r.id, p))
                }
            } catch (e: CancellationException) {
                throw e
            } catch (_: Exception) {
                // tried again next time
            }
        }
    }

    fun pick(id: String) {
        if (_state.value.room?.id == id) return
        _state.update { it.copy(shown = id, art = null, failed = false) }
        draw()
    }

    fun clear() {
        listOf(loading, drawing, leaving).forEach { it?.cancel() }
        _state.value = RoomUi()
        store.clear()
    }

    private fun show(rooms: List<HomeRoom>) {
        val old = _state.value
        val same = old.room != null && old.room == rooms.firstOrNull { it.id == old.shown } ?: rooms.firstOrNull()
        _state.update { it.copy(rooms = rooms, art = if (same) it.art else null, failed = false) }
        if (!same) drawing?.cancel()
        draw()
    }

    private fun draw() {
        val room = _state.value.room ?: return
        if (_state.value.art != null || drawing?.isActive == true) return
        drawing = scope.launch {
            val lamps = room.lamps.map { it.layer.image }.toSet()
            try {
                val art = withContext(Dispatchers.Default) {
                    room.pictures.associateWith { p ->
                        store.get(room, p)?.let { saved -> runCatching { decode(saved, p in lamps) }.getOrNull() } ?: run {
                            val bytes = checkNotNull(api()).homeRoomPicture(room.id, p)
                            decode(bytes, p in lamps).also { store.put(room, p, bytes) }
                        }
                    }
                }
                _state.update { if (it.room == room) it.copy(art = art, failed = false) else it }
            } catch (e: CancellationException) {
                throw e
            } catch (_: Exception) {
                _state.update { if (it.room == room) it.copy(failed = true) else it }
            }
        }
    }

    // ---- switching ----

    fun states(room: HomeRoom, h: HomeUi = home.state.value, p: PlugsUi? = plugs.state.value): List<LampState> =
        room.lamps.map { RoomLogic.lampState(it, h.home.takeIf { _ -> !h.stale }, p?.plugs.takeIf { _ -> p?.stale == false }, p?.starting.orEmpty()) }

    /** A tap on lamp [i], in the picture or on its switch. A critical plug asks before it goes off. */
    fun flip(room: HomeRoom, i: Int) {
        val st = states(room).getOrNull(i) ?: return
        if (st.on && st.critical && st.plug != null) plugs.ask(st.plug) else set(room, i, st, !st.on)
    }

    /** Everything in the room off, or on when nothing is; critical plugs keep their state. */
    fun all(room: HomeRoom) {
        val now = states(room)
        val on = !RoomLogic.anyOn(now)
        RoomLogic.allTargets(now, on).forEach { set(room, it, now[it], on) }
    }

    private fun set(room: HomeRoom, i: Int, st: LampState, on: Boolean) {
        if (!st.reachable) return
        when {
            st.plug != null && on && room.lamps[i].standbyW != null -> plugs.start(st.plug, restart = st.standby)
            st.plug != null -> plugs.set(st.plug, on)
            st.light != null && st.light.group -> home.setGroup(st.light.id, on = on)
            st.light != null -> home.setLight(st.light.id, on = on)
        }
    }

    companion object {
        const val KEY = "home/rooms"
    }
}

private const val MAX_WIDTH = 1080 // as wide as a phone needs; the pictures are held decoded, one per lamp

private fun decodeRoomPicture(bytes: ByteArray, lamp: Boolean): RoomArt {
    val bmp = ImageDecoder.decodeBitmap(ImageDecoder.createSource(ByteBuffer.wrap(bytes))) { d, info, _ ->
        d.allocator = ImageDecoder.ALLOCATOR_SOFTWARE // its pixels are read below
        val w = info.size.width
        if (w > MAX_WIDTH) d.setTargetSize(MAX_WIDTH, (info.size.height.toLong() * MAX_WIDTH / w).toInt().coerceAtLeast(1))
    }.let { if (it.config == Bitmap.Config.ARGB_8888) it else it.copy(Bitmap.Config.ARGB_8888, false) }
    val glow = if (lamp) GlowMap.of(bmp.width, bmp.height) { y, into -> bmp.getPixels(into, 0, bmp.width, 0, y, bmp.width, 1) } else null
    return RoomArt(bmp.asImageBitmap(), glow)
}
