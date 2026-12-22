package io.github.jarvis.companion

import java.io.File
import javax.xml.parsers.DocumentBuilderFactory
import org.junit.Assert.assertTrue
import org.junit.Test

/** Every translatable key in values/strings.xml must also exist in values-de/strings.xml. */
class StringsParityTest {
    private fun names(path: String, onlyTranslatable: Boolean): Set<String> {
        val f = listOf("src/main/res/$path", "app/src/main/res/$path").map(::File).first { it.exists() }
        val doc = DocumentBuilderFactory.newInstance().newDocumentBuilder().parse(f)
        val out = mutableSetOf<String>()
        val nodes = doc.documentElement.childNodes
        for (i in 0 until nodes.length) {
            val n = nodes.item(i) as? org.w3c.dom.Element ?: continue
            if (n.tagName !in setOf("string", "plurals", "string-array")) continue
            if (onlyTranslatable && n.getAttribute("translatable") == "false") continue
            out += n.getAttribute("name")
        }
        return out
    }

    @Test
    fun everyEnglishStringHasAGermanTranslation() {
        for (file in listOf("strings.xml", "front.xml")) {
            val missing = names("values/$file", true) - names("values-de/$file", false)
            assertTrue("Missing in values-de/$file: ${missing.sorted()}", missing.isEmpty())
        }
    }
}
