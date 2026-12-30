package io.github.jarvis.companion

import io.github.jarvis.companion.data.GlideLogic
import io.github.jarvis.companion.data.HomeGlide
import io.github.jarvis.companion.data.LampState
import io.github.jarvis.companion.data.RoomLamp
import io.github.jarvis.companion.data.RoomLayer
import io.github.jarvis.companion.data.RoomLogic
import io.github.jarvis.companion.data.parseHome
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Test

/** The light mode "Colour glide" in the Home section. */
class HomeGlideTest {
    private fun lamp(id: String, color: Boolean, glide: String = "null") =
        """{"id":"$id","name":"Lamp $id","on":true,"brightness":50,"dimmable":true,"color":$color,"color_temperature":true,"glide":$glide}"""

    private val ocean = """{"palette":"ocean","speed":"slow"}"""
    private val choices = ""","glide":{"palettes":[{"id":"ocean","name":{"en":"Ocean","de":"Ozean"},"colors":["#0046ff","#00dcc8"]}],
        "speeds":[{"id":"slow","name":{"en":"Slow","de":"Langsam"},"seconds":30.0}],"default":{"palette":"ocean","speed":"slow"}}"""

    private fun home(extra: String = choices) = parseHome(
        JSONObject(
            """{"groups":[{"id":"r","kind":"room","name":"Shed","grouped_light":"g1","on":true,"brightness":50,"scenes":[],"glide":$ocean,
            "lights":[${lamp("1", true, ocean)},${lamp("2", false)}]}],"other_lights":[${lamp("3", true)},${lamp("4", false)}],"any_on":true$extra}""",
        ),
    )

    @Test fun theChoicesAndTheModeAreRead() {
        val h = home()
        val g = h.glides!!
        assertEquals(listOf(0xFF0046FFL, 0xFF00DCC8L), g.palettes[0].colors)
        assertEquals("Ozean", g.paletteName(h.groups[0].glide!!, "de"))
        assertEquals("Ocean", g.paletteName(HomeGlide("ocean", "slow"), "en"))
        assertEquals("a newer palette", "neon", g.paletteName(HomeGlide("neon", "slow"), "en"))
        assertEquals(HomeGlide("ocean", "slow"), h.groups[0].lights[0].glide)
        assertNull(h.otherLights[0].glide)
        assertNull("an older server", home("").glides)
    }

    @Test fun onlyWhatHasColoursOffersIt() {
        val h = home()
        assertEquals("grouped_light", GlideLogic.of(h.groups[0])!!.targets.single().type)
        assertNull(GlideLogic.of(h.otherLights[1]))
        assertNull(GlideLogic.of("Shed", listOf(LampState())))
    }

    @Test fun theLampsOfARoomPictureStartTogether() {
        val h = home()
        val states = listOf("Shed", "Lamp 3", "Lamp 4").map { RoomLogic.lampState(RoomLamp(RoomLayer("x.webp", 0.4f), false, it, it), h, null) }
        val s = GlideLogic.of("Shed", states)!!
        assertEquals(listOf("g1", "3"), s.targets.map { it.id })
        assertEquals("ocean", s.now?.palette)
        val b = GlideLogic.body(s.targets, HomeGlide("ocean", "slow"))
        assertEquals("glide", b.getString("action"))
        assertEquals("g1", b.getString("id"))
        assertEquals("3", b.getJSONArray("with").getJSONObject(0).getString("id"))
        assertEquals("slow", b.getString("speed"))
        val end = GlideLogic.body(s.targets.take(1), null)
        assertFalse(end.getBoolean("on"))
        assertFalse(end.has("palette") || end.has("with"))
    }
}
