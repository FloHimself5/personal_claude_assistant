package io.github.jarvis.companion.vault

/**
 * Local rule (runs on the phone, before any upload): does the text sent with an attachment ask for the vault?
 * EN/DE, case-insensitive: "vault", "tresor", "in den tresor", "put this in the vault", "geheim speichern".
 * A match routes the files into the vault (encrypted here); the server never sees them in plaintext.
 */
object VaultIntent {
    private val WORD = Regex("""(?iu)(^|[^\p{L}\p{N}])(vault|tresor|tresors)([^\p{L}\p{N}]|$)""")
    private val PHRASES = listOf(
        Regex("""(?iu)\bgeheim\s+(speichern|ablegen|aufbewahren)\b"""),
        Regex("""(?iu)\bsicher\s+verwahren\b"""),
        Regex("""(?iu)\bkeep\s+(this\s+|it\s+)?secret\b"""),
    )

    fun wantsVault(text: String?): Boolean {
        val t = text?.trim().orEmpty()
        if (t.isEmpty()) return false
        return WORD.containsMatchIn(t) || PHRASES.any { it.containsMatchIn(t) }
    }

    /** The only thing Jarvis learns about a vault save: the names, never the content. */
    fun chatNote(names: List<String>): String = when (names.size) {
        0 -> ""
        1 -> "Saved '${names[0]}' to the vault 🔒"
        else -> "Saved ${names.size} files to the vault 🔒: " + names.joinToString(", ") { "'$it'" }
    }
}
