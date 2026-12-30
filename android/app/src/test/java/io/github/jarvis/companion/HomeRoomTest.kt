package io.github.jarvis.companion

import io.github.jarvis.companion.data.Api
import io.github.jarvis.companion.data.GlowMap
import io.github.jarvis.companion.data.HomeGroup
import io.github.jarvis.companion.data.HomeLight
import io.github.jarvis.companion.data.HomeState
import io.github.jarvis.companion.data.LampState
import io.github.jarvis.companion.data.OfflineCache
import io.github.jarvis.companion.data.Plug
import io.github.jarvis.companion.data.RoomLamp
import io.github.jarvis.companion.data.RoomLayer
import io.github.jarvis.companion.data.RoomLogic
import io.github.jarvis.companion.data.RoomPictureStore
import io.github.jarvis.companion.data.parseRooms
import io.github.jarvis.companion.ui.HomeController
import io.github.jarvis.companion.ui.HomeRoomController
import io.github.jarvis.companion.ui.PlugsController
import io.github.jarvis.companion.ui.RoomArt
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.cancel
import org.json.JSONObject
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File
import java.nio.file.Files
import java.util.concurrent.CopyOnWriteArrayList

/** The room picture of the Home tab, with a made-up room. */
class HomeRoomTest {
    private fun rooms(tag: String = "a1", dusk: String = "dusk.webp") = """{"rooms":[{"id":"shed","name":"Garden shed","width":1500,"height":1240,"day":null,"dusk":"$dusk",
        "always":[{"image":"lantern.webp","day_opacity":0.25}],
        "lamps":[{"image":"bench.webp","day_opacity":0.4,"kind":"light","target":"Workbench","name":"Bench","standby_w":null},
                 {"image":"radio.webp","day_opacity":0.4,"kind":"plug","target":"Radio","name":"Radio","standby_w":10},
                 {"image":"freezer.webp","day_opacity":0.4,"kind":"plug","target":"Freezer","name":"Freezer","standby_w":null}],
        "versions":{"dusk.webp":"$tag","lantern.webp":"a1","bench.webp":"a1","radio.webp":"a1","freezer.webp":"a1"}}]}"""

    // ---- the rules ----

    private val lamp = HomeLight("l1", "Window lamp", true, 50, true, false, false)
    private val home = HomeState(listOf(HomeGroup("r", "room", "Workbench", "g1", true, 100, listOf(lamp), emptyList())), emptyList(), null, true)
    private fun light(target: String) = RoomLamp(RoomLayer("x.webp", 0.4f), false, target, target)
    private fun plug(standby: Double? = null) = RoomLamp(RoomLayer("x.webp", 0.4f), true, "Radio", "Radio", standby)
    private fun radio(on: Boolean, w: Double?, reachable: Boolean = true) = listOf(Plug("Radio", false, reachable, on, w))

    @Test fun aLightIsFoundByNameTheGroupFirst() {
        assertEquals("g1", RoomLogic.lampState(light(" workBENCH "), home, null).light!!.id)
        val single = RoomLogic.lampState(light("window  lamp"), home, null)
        assertFalse(single.light!!.group)
        assertEquals("dimmed to half", 0.7f, single.level, 0.001f)
        assertFalse(RoomLogic.lampState(light("Attic"), home, null).reachable)
        assertFalse("unknown state", RoomLogic.lampState(light("Workbench"), null, null).reachable)
    }

    @Test fun aDeviceInStandbyIsOffUntilItStarts() {
        assertTrue(RoomLogic.lampState(plug(), null, radio(true, 2.0)).on)
        val standby = RoomLogic.lampState(plug(10.0), null, radio(true, 2.0))
        assertTrue(!standby.on && standby.standby && standby.reachable)
        assertTrue(RoomLogic.lampState(plug(10.0), null, radio(true, 40.0)).on)
        assertTrue(RoomLogic.lampState(plug(10.0), null, radio(false, 0.0), setOf("Radio")).on)
        assertFalse(RoomLogic.lampState(plug(10.0), null, radio(true, null, reachable = false)).on)
    }

    @Test fun roomOffLeavesCriticalAndUnreachableAlone() {
        val s = listOf(LampState(true, true), LampState(true, true, critical = true), LampState(), LampState(true, false))
        assertTrue(RoomLogic.anyOn(s))
        assertEquals(listOf(0), RoomLogic.allTargets(s, on = false))
        assertEquals(listOf(3), RoomLogic.allTargets(s, on = true))
    }

    @Test fun switchesFitTheWidth() {
        assertEquals(listOf(1, 2, 3, 2, 3), (1..5).map { RoomLogic.columns(it, 1f) })
        assertEquals(2, RoomLogic.columns(3, 1.5f))
    }

    // ---- the tap ----

    /** 480 x 400, a glow of [alpha] in the box, a tenth of it everywhere else. */
    private fun glow(x: IntRange, y: IntRange, alpha: Int = 200) = GlowMap.of(480, 400) { row, into ->
        for (i in into.indices) into[i] = ((if (row in y && i in x) alpha else alpha / 10) shl 24) or 0xFFCC66
    }

    @Test fun aTapMeansTheLampThatGlowsThere() {
        val maps = listOf(glow(50..150, 50..150), glow(300..400, 200..300, alpha = 60), null)
        assertEquals(0, GlowMap.hit(maps, 100 / 480f, 100 / 400f))
        assertEquals("a weak lamp counts by its own scale", 1, GlowMap.hit(maps, 350 / 480f, 250 / 400f))
        assertEquals("just beside it", 1, GlowMap.hit(maps, 410 / 480f, 250 / 400f))
        assertNull("an empty corner", GlowMap.hit(maps, 0.05f, 0.95f))
        assertNull("outside", GlowMap.hit(maps, 1.2f, 0.5f))
        assertNull("a black picture", GlowMap.hit(listOf(glow(0..1, 0..1, alpha = 0)), 0.5f, 0.5f))
    }

    // ---- the description ----

    @Test fun readsARoom() {
        val r = parseRooms(JSONObject(rooms())).single()
        assertNull(r.day)
        assertEquals(listOf("dusk.webp", "lantern.webp", "bench.webp", "radio.webp", "freezer.webp"), r.pictures)
        assertEquals("shed_a1_dusk.webp", r.fileName("dusk.webp"))
        assertEquals(listOf(null, 10.0, null), r.lamps.map { it.standbyW })
        assertEquals(listOf(false, true, true), r.lamps.map { it.plug })
    }

    @Test fun oddNamesNeverBecomeFiles() {
        assertTrue(parseRooms(JSONObject(rooms(dusk = "../dusk.webp"))).isEmpty())
        assertTrue(parseRooms(JSONObject(rooms().replace("\"shed\"", "\"../shed\""))).isEmpty())
        assertFalse(parseRooms(JSONObject(rooms(tag = "../x"))).single().fileName("dusk.webp").contains(".."))
        assertTrue(parseRooms(JSONObject("{}")).isEmpty())
    }

    // ---- loading and switching ----

    private val dir: File = Files.createTempDirectory("room").toFile()
    private val scope = CoroutineScope(Dispatchers.Default.limitedParallelism(1) + Job())
    private val log = CopyOnWriteArrayList<String>()
    private val on = java.util.concurrent.ConcurrentHashMap(mapOf("Radio" to true, "Freezer" to true))
    @Volatile private var list: Pair<Int, String> = 200 to rooms()
    @Volatile private var lit = true

    private fun homeJson() = """{"groups":[{"id":"r","kind":"room","name":"Workbench","grouped_light":"g1","on":$lit,"brightness":100}],"any_on":$lit}"""
    private fun plugJson(n: String) = """{"name":"$n","critical":${n == "Freezer"},"reachable":true,"on":${on[n]},"power_w":2.0}"""

    private val server = TestServer(parallel = true) { r ->
        log += r
        when {
            r == "GET /home/rooms" -> list
            r.startsWith("GET /home/rooms/") -> 200 to "picture"
            r == "POST /home" -> { lit = !lit; 200 to """{"ok":true,"home":${homeJson()}}""" }
            r.startsWith("GET /home") -> 200 to homeJson()
            r == "GET /plugs" -> 200 to """{"plugs":[${plugJson("Radio")},${plugJson("Freezer")}]}"""
            r.startsWith("POST /plugs/") -> r.substringAfterLast('/').let { n -> on[n] = log.count { it == r } % 2 == 0; 200 to plugJson(n) }
            else -> 404 to "{}"
        }
    }
    @Volatile private var url = server.url

    private inner class App {
        val api = { Api(url, "t") }
        val home = HomeController(scope, api) {}
        val plugs = PlugsController(scope, api, restartMs = 20, startMs = 60_000)
        val room = HomeRoomController(scope, api, home, plugs, OfflineCache(File(dir, "cache.json")), RoomPictureStore(File(dir, "rooms")), decode = { _, _ -> RoomArt(null, null) })
        val shown get() = room.state.value.room!!
        fun states() = room.states(shown)
        fun ready() = apply {
            home.refresh(); plugs.refresh(); room.open()
            TestServer.until { room.state.value.art != null && home.state.value.home != null && plugs.state.value.plugs != null }
        }
    }

    private fun pictures() = log.count { it.startsWith("GET /home/rooms/") }

    @After fun tearDown() {
        scope.cancel()
        server.close()
        dir.deleteRecursively()
    }

    @Test fun theRoomOpensWithoutAConnectionOnceItWasSeen() {
        App().ready()
        TestServer.until { File(dir, "rooms").list()!!.count { !it.endsWith(".tmp") } == 5 }
        assertEquals("each picture once", 5, pictures())
        url = "http://127.0.0.1:1"
        val later = App()
        later.home.refresh(); later.plugs.refresh(); later.room.open()
        TestServer.until { later.room.state.value.art != null && later.home.state.value.stale && later.plugs.state.value.stale }
        assertEquals("Garden shed", later.shown.name)
        assertTrue("unknown lamps rest", later.states().none { it.reachable || it.on })
        assertEquals(5, pictures())
    }

    @Test fun aStateFromBeforeTheConnectionWasLostIsNotShown() {
        val app = App().ready()
        assertTrue(app.states()[0].on)
        url = "http://127.0.0.1:1"
        app.home.refresh(quiet = true)
        TestServer.until { app.home.state.value.stale }
        assertNotNull("the list keeps it", app.home.state.value.home)
        assertFalse(app.states()[0].reachable)
    }

    @Test fun aNewPictureIsLoadedAndTheOldOneRemoved() {
        App().ready()
        TestServer.until { pictures() == 5 }
        list = 200 to rooms(tag = "b2")
        App().ready()
        val files = { File(dir, "rooms").list()!!.toList() }
        TestServer.until { "shed_b2_dusk.webp" in files() && "shed_a1_dusk.webp" !in files() }
        assertEquals(6, pictures())
    }

    @Test fun withoutARoomThereIsNoPicture() {
        App().ready()
        for (answer in listOf(200 to """{"rooms":[]}""", 404 to """{"detail":"Not Found"}""")) {
            list = answer
            val app = App()
            app.room.open()
            TestServer.until { app.room.state.value.rooms.isEmpty() }
            assertNull(app.room.state.value.room)
        }
        url = "http://127.0.0.1:1"
        val offline = App()
        offline.room.open()
        assertTrue("nor from the saved copy", offline.room.state.value.rooms.isEmpty())
    }

    @Test fun aTapSwitchesTheLightAndThePictureFollowsAtOnce() {
        val app = App().ready()
        app.room.flip(app.shown, 0)
        assertFalse(app.states()[0].on)
        TestServer.until { "POST /home" in log && !lit }
        assertFalse(app.states()[0].on)
    }

    @Test fun aDeviceInStandbyIsStartedByCuttingItsPlug() {
        val app = App().ready()
        assertFalse("2 W is standby", app.states()[1].on)
        app.room.flip(app.shown, 1)
        TestServer.until { app.states()[1].on }
        TestServer.until { log.count { it == "POST /plugs/Radio" } == 2 && on["Radio"] == true }
        assertTrue("still starting", app.states()[1].on)
    }

    @Test fun aCriticalPlugAsksFirstAndRoomOffLeavesItOn() {
        val app = App().ready()
        app.room.flip(app.shown, 2)
        assertEquals("Freezer", app.plugs.state.value.confirm)
        app.plugs.dismissConfirm()
        app.room.all(app.shown)
        TestServer.until { !lit }
        assertFalse("POST /plugs/Freezer" in log)
        assertTrue(app.states()[2].on)
    }

    @Test fun unpairingRemovesThePictures() {
        val app = App().ready()
        TestServer.until { pictures() == 5 }
        app.room.clear()
        assertNull(app.room.state.value.room)
        TestServer.until { !File(dir, "rooms").exists() }
    }
}
