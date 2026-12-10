package io.github.jarvis.companion

import io.github.jarvis.companion.files.FileKind
import io.github.jarvis.companion.files.FileKinds
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotEquals
import org.junit.Test

class FileKindsTest {
    @Test
    fun kinds() {
        assertEquals(FileKind.PDF, FileKinds.kind("report.PDF"))
        assertEquals(FileKind.IMAGE, FileKinds.kind("x", "image/png"))
        assertEquals(FileKind.MARKDOWN, FileKinds.kind("notes.md"))
        assertEquals(FileKind.TEXT, FileKinds.kind("data.csv"))
        assertEquals(FileKind.OTHER, FileKinds.kind("deck.pptx"))
        assertEquals(FileKind.OTHER, FileKinds.kind("logo.svg", "image/svg+xml"))
    }

    @Test
    fun cacheNameIgnoresSignature() {
        val a = FileKinds.cacheName("https://h/api/v1/files/abc?exp=1&sig=x", "r.pdf")
        val b = FileKinds.cacheName("https://h/api/v1/files/abc?exp=2&sig=y", "r.pdf")
        assertEquals(a, b)
        assertNotEquals(a, FileKinds.cacheName("https://h/api/v1/files/abd?exp=1&sig=x", "r.pdf"))
        assertEquals(true, a.endsWith("_r.pdf"))
        assertEquals("my_file.txt", FileKinds.safe("../my file.txt"))
    }

    @Test
    fun evictsOldestUntilUnderCap() {
        val files = listOf(Triple("new", 40L, 3L), Triple("old", 50L, 1L), Triple("mid", 30L, 2L))
        assertEquals(listOf("old"), FileKinds.evict(files, 80))
        assertEquals(listOf("old", "mid"), FileKinds.evict(files, 40))
        assertEquals(emptyList<String>(), FileKinds.evict(files, 200))
    }
}
