package io.github.jarvis.companion

import io.github.jarvis.companion.data.Strings
import java.io.File
import java.util.Locale

/** English [Strings] for JVM tests: resource ids (from the generated `R.string`) resolved against `values/strings.xml` and `front.xml`. */
object S : Strings {
    private val module = File(System.getProperty("user.dir") ?: ".").let { if (File(it, "src/main").exists()) it else File(it, "app") }

    private val names: Map<Int, String> by lazy {
        Class.forName("io.github.jarvis.companion.R\$string").fields.associate { it.getInt(null) to it.name }
    }

    private val texts: Map<String, String> by lazy {
        Regex("""<string name="([^"]+)"[^>]*>(.*?)</string>""", RegexOption.DOT_MATCHES_ALL)
            .findAll(listOf("strings.xml", "front.xml").joinToString("\n") { File(module, "src/main/res/values/$it").readText() })
            .associate { it.groupValues[1] to unescape(it.groupValues[2]) }
    }

    private fun unescape(s: String) = s.replace("\\'", "'").replace("\\\"", "\"").replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&")

    override fun get(id: Int, vararg args: Any): String {
        val name = names[id] ?: error("unknown string id $id")
        val text = texts[name] ?: error("no English text for $name")
        return String.format(Locale.ROOT, text, *args)
    }
}
