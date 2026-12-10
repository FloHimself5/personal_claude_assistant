package io.github.jarvis.companion.location

import java.io.File

/**
 * Small persistent FIFO of OwnTracks JSON messages waiting for upload (one per line, newest last).
 * Holds at most [cap] entries; the oldest are dropped when full.
 */
class PointQueue(private val file: File, private val cap: Int = CAP) {
    private val items = ArrayList<String>()

    init {
        if (file.isFile) {
            items += file.readLines().filter { it.isNotBlank() }.takeLast(cap)
        }
    }

    @get:Synchronized
    val size: Int get() = items.size

    @Synchronized
    fun add(line: String) {
        require('\n' !in line) { "one message per line" }
        items += line
        while (items.size > cap) items.removeAt(0)
        save()
    }

    @Synchronized
    fun peek(n: Int): List<String> = items.take(n)

    /** Removes the first [n] entries (after they were uploaded or rejected). */
    @Synchronized
    fun drop(n: Int) {
        repeat(min(n, items.size)) { items.removeAt(0) }
        save()
    }

    @Synchronized
    fun clear() {
        items.clear()
        save()
    }

    private fun min(a: Int, b: Int) = if (a < b) a else b

    private fun save() {
        val tmp = File(file.path + ".tmp")
        tmp.writeText(items.joinToString("\n"))
        if (!tmp.renameTo(file)) {
            file.writeText(items.joinToString("\n"))
            tmp.delete()
        }
    }

    companion object {
        const val CAP = 500
    }
}
