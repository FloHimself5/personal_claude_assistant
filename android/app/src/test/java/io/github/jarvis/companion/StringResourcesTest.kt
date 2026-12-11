package io.github.jarvis.companion

import java.io.File
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

/** M11: strings live in `values/` (English, default) and `values-de/`; no visible text hard-coded in UI code. */
class StringResourcesTest {
    private val module = File(System.getProperty("user.dir") ?: ".").let { if (File(it, "src/main").exists()) it else File(it, "app") }

    private fun keys(dir: String): Map<String, String> =
        Regex("""<string name="([^"]+)"[^>]*>(.*?)</string>""", RegexOption.DOT_MATCHES_ALL)
            .findAll(File(module, "src/main/res/$dir/strings.xml").readText()).associate { it.groupValues[1] to it.groupValues[2] }

    @Test
    fun keyStringsExistInBothLocales() {
        val en = keys("values")
        val de = keys("values-de")
        for (k in listOf("group_system", "sys_instances", "help_admin", "inst_restart", "nt_quiet_title", "ui_send", "w_learn_due", "sec_server_title", "hr_title", "nf_connected")) {
            assertTrue("missing in English: $k", k in en)
            assertTrue("missing in German: $k", k in de)
        }
        assertEquals("Instances", en["sys_instances"])
        assertEquals("Instanzen", de["sys_instances"])
    }

    @Test
    fun everyKeyOfTheNewScreensIsTranslated() {
        val en = keys("values")
        val de = keys("values-de")
        val prefixes = listOf("ui_", "inst_", "sys_", "w_", "nf_", "nt_quiet", "vm_", "cap_", "hr_", "help_", "inbox_", "qa_", "chat_thumb", "jt_", "vault_")
        val missing = en.keys.filter { k -> prefixes.any { k.startsWith(it) } && k !in de }
        assertTrue("not translated: $missing", missing.isEmpty())
    }

    @Test
    fun formatArgumentsMatchBetweenLocales() {
        val en = keys("values")
        val de = keys("values-de")
        val arg = Regex("%\\d\\$[sd]")
        for ((k, v) in en) {
            val d = de[k] ?: continue
            assertEquals("format args differ in $k", arg.findAll(v).map { it.value }.toSortedSet(), arg.findAll(d).map { it.value }.toSortedSet())
        }
    }

    @Test
    fun noPlainTextLiteralsInUiCode() {
        val root = File(module, "src/main/java/io/github/jarvis/companion")
        val call = Regex("""\b(Text|Pill|MonoLabel|Chip|VocabChip|Hint)\(\s*"([^"$\\]*[A-Za-zÄÖÜäöü]{2}[^"$\\]*)"""")
        val allowed = setOf("FR +")
        val hits = root.walkTopDown().filter { it.extension == "kt" }
            .flatMap { f -> call.findAll(f.readText()).map { f.name to it.groupValues[2] } }
            .filter { it.second !in allowed }.toList()
        assertTrue("hard-coded UI strings: $hits", hits.isEmpty())
    }

    /** M11 rest: logic classes (and controllers) take [io.github.jarvis.companion.data.Strings]; no phrase literals left in them. */
    @Test
    fun noPhraseLiteralsInLogicClasses() {
        val root = File(module, "src/main/java/io/github/jarvis/companion")
        val files = listOf("data/Jobs.kt", "data/Learn.kt", "data/Kitchen.kt", "widget/WidgetFeeds.kt", "ui/MoneyController.kt", "ui/KitchenController.kt")
        val literal = Regex(""""((?:[^"\\]|\\.)*)"""")
        val phrase = Regex("""[A-Za-zÄÖÜäöü]{3}.* .*[A-Za-zÄÖÜäöü]{2}|[A-Za-zÄÖÜäöü]{3,}[.!?…]""")
        val allowed = setOf("Erkläre mir das französische Wort/den Satz „", "/learn start", "web search", "this month", "last month", "this year") // server period phrases / protocol values
        val hits = files.flatMap { name ->
            val lines = File(root, name).readLines().filterNot { it.trim().startsWith("*") || it.trim().startsWith("/") }
            lines.flatMap { l -> literal.findAll(l).map { it.groupValues[1] }.filter { s -> '$' !in s && phrase.containsMatchIn(s) }.map { name to it } }
        }.filter { (_, s) -> allowed.none { s.startsWith(it) } && !s.contains("LIKE") }
        assertTrue("hard-coded phrases in logic classes: $hits", hits.isEmpty())
    }

    @Test
    fun newLogicStringsExistInBothLocales() {
        val en = keys("values")
        val de = keys("values-de")
        val logic = listOf("ui_job_needs_you", "ui_vs_due", "ui_vocab_practice", "ui_learn_start_due", "ui_percent", "ui_cookable", "w_commute_on_time", "w_park_last_by", "w_agents_none", "ui_money_settled", "ui_kitchen_cooked")
        for (k in logic) {
            assertTrue("missing in English: $k", k in en)
            assertTrue("missing in German: $k", k in de)
        }
    }
}
