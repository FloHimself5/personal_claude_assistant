package io.github.jarvis.companion.files

import io.github.jarvis.companion.data.writeAtomic
import org.json.JSONObject
import java.io.File

/**
 * Library files the user chose to "keep offline": real copies in a folder that is never trimmed (unlike the viewer
 * cache). The vault (end-to-end locked area) is never kept here; its files stay encrypted and are fetched on demand.
 */
class KeptFiles(private val dir: File) {
    private val index get() = File(dir, "kept.json")

    private fun load(): MutableMap<String, String> {
        val m = linkedMapOf<String, String>()
        runCatching {
            val o = JSONObject(index.readText())
            o.keys().forEach { m[it] = o.getString(it) }
        }
        return m
    }

    private fun save(m: Map<String, String>) {
        dir.mkdirs()
        val o = JSONObject()
        m.forEach { (k, v) -> o.put(k, v) }
        writeAtomic(index, o.toString())
    }

    /** Ids whose copy is really on disk. */
    fun ids(): Set<String> = load().keys.filter { fileFor(it) != null }.toSet()

    /** The kept copy of library file [id], or null. */
    fun fileFor(id: String): File? = load()[id]?.let { File(dir, it) }?.takeIf { it.isFile && it.length() > 0 }

    /** Keeps [id]: [download] writes the bytes to the given file. */
    suspend fun keep(id: String, name: String, download: suspend (File) -> Unit) {
        dir.mkdirs()
        val stored = FileKinds.cacheName("/library/$id/download", name)
        download(File(dir, stored))
        save(load().also { it[id] = stored })
    }

    fun remove(id: String) {
        val m = load()
        m.remove(id)?.let { File(dir, it).delete() }
        save(m)
    }

    companion object {
        fun of(ctx: android.content.Context) = KeptFiles(File(ctx.filesDir, "kept_files"))
    }
}
