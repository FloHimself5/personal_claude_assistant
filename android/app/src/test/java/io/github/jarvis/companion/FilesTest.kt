package io.github.jarvis.companion

import io.github.jarvis.companion.data.FilesLogic
import io.github.jarvis.companion.data.LibFacet
import io.github.jarvis.companion.data.LibFacets
import io.github.jarvis.companion.data.LibSort
import io.github.jarvis.companion.ui.BadgeLogic
import io.github.jarvis.companion.ui.MorePage
import io.github.jarvis.companion.ui.RowBadge
import io.github.jarvis.companion.ui.Spaces
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class FilesTest {
    private fun item(extra: String = "") = JSONObject(
        """{"id":"lib:12","source":"library","title":"Insurer letter","kind":"Letters","sender":"Insurer","date":"2026-12-01","year":2026,
        "added":"2026-12-11T10:00:00+00:00","tags":["insurance","tax"],"size":48213,"mime":"application/pdf","filename":"scan.pdf","summary":"Premium due",
        "locked":false,"has_file":true,"category":"paperwork","needs_attention":"Deadline 2026-12-20: pay premium",
        "thumbnail_url":"/api/v1/library/lib:12/thumbnail","download_url":"/api/v1/library/lib:12/download"$extra}""",
    ).let(FilesLogic::parseItem)

    @Test
    fun parsesAnItem() {
        val i = item(""","snippet":"a [match] here" """)
        assertEquals("lib:12", i.id)
        assertEquals(2026, i.year)
        assertEquals(listOf("insurance", "tax"), i.tags)
        assertTrue(i.hasThumb)
        assertTrue(i.hasFile)
        assertEquals("Deadline 2026-12-20: pay premium", i.needsAttention)
        assertEquals("a match here", FilesLogic.plainSnippet(i.snippet))
    }

    @Test
    fun nullFieldsAreHandled() {
        val i = FilesLogic.parseItem(
            JSONObject("""{"id":"receipt:5","source":"receipt","title":"","filename":"r.txt","kind":"Receipts","year":null,"needs_attention":null,"thumbnail_url":null,"download_url":null,"has_file":false,"tags":[]}"""),
        )
        assertEquals("r.txt", i.title)
        assertNull(i.year)
        assertNull(i.needsAttention)
        assertFalse(i.hasThumb)
    }

    @Test
    fun itemSurvivesTheOfflineCache() {
        val i = item()
        assertEquals(i, FilesLogic.parseItem(FilesLogic.itemJson(i)))
    }

    @Test
    fun parsesListFacetsStorageTrashAndUndo() {
        val page = FilesLogic.parsePage(JSONObject("""{"items":[{"id":"lib:1","title":"A"},{"id":"lib:2","title":"B"}],"total":5,"offset":0,"limit":30}"""))
        assertEquals(2, page.items.size)
        assertEquals(5, page.total)
        val f = FilesLogic.parseFacets(JSONObject("""{"kinds":[{"name":"Letters","count":3},{"name":"Vault","count":1}],"senders":[{"name":"Insurer","count":2}],"years":[{"name":2026,"count":3}],"tags":[],"total":4}"""))
        assertEquals("2026", f.years.single().name)
        assertEquals(4, f.total)
        val st = FilesLogic.parseStorage(JSONObject("""{"total_bytes":900,"kinds":[{"kind":"Letters","bytes":500,"count":2}],"trash":{"bytes":40,"count":1}}"""))
        assertEquals(900L, st.totalBytes)
        assertEquals(1, st.trashCount)
        val tr = FilesLogic.parseTrash(JSONObject("""{"items":[{"id":"lib:9","title":"Old","kind":"Other","size":10,"deleted_at":"2026-12-01"}]}"""))
        assertEquals("lib:9", tr.single().id)
        assertEquals("lib:12", FilesLogic.parseUndo(JSONObject("""{"ok":true,"permanent":false,"undo":{"restore":"lib:12"}}""")).restoreId)
        val patch = FilesLogic.parseUndo(JSONObject("""{"item":{},"undo":{"title":"Old"}}"""))
        assertEquals("Old", patch.patch?.optString("title"))
        assertNull(patch.restoreId)
        assertNull(FilesLogic.parseUndo(JSONObject("""{"ok":true,"permanent":true,"undo":null}""")).restoreId)
    }

    @Test
    fun listQueryEncodesFilters() {
        val q = FilesLogic.listQuery("Letters", "A&B", "2026", null, LibSort.TITLE, false, 30, 100) { java.net.URLEncoder.encode(it, "UTF-8") }
        assertEquals("kind=Letters&sender=A%26B&year=2026&sort=title&order=asc&offset=30&limit=100", q)
    }

    @Test
    fun kindFoldersKeepOrderAndVaultLast() {
        val facets = LibFacets(kinds = listOf(LibFacet("Photos", 4), LibFacet("Letters", 2), LibFacet("Vault", 3), LibFacet("Custom", 1)))
        val names = FilesLogic.kindFolders(facets).map { it.name }
        assertEquals(listOf("Letters", "Photos", "Custom", "Vault"), names)
        // an empty library still shows the locked Vault folder and, on request, every kind
        assertEquals(listOf("Vault"), FilesLogic.kindFolders(LibFacets()).map { it.name })
        assertEquals(FilesLogic.KINDS + "Vault", FilesLogic.kindFolders(LibFacets(), showEmpty = true).map { it.name })
    }

    @Test
    fun chipsOnlyShowValuesOfTheKindUnlessTruncated() {
        val all = listOf(LibFacet("Insurer", 5), LibFacet("Bank", 2), LibFacet("Shop", 1))
        val items = listOf(item())
        assertEquals(listOf("Insurer"), FilesLogic.chips(all, items, 1, FilesLogic::senderOf).map { it.name })
        assertEquals(3, FilesLogic.chips(all, items, 40, FilesLogic::senderOf).size)
    }

    @Test
    fun sendersBiggestFirst() {
        val f = LibFacets(senders = listOf(LibFacet("b", 1), LibFacet("a", 1), LibFacet("c", 9), LibFacet("", 4)))
        assertEquals(listOf("c", "a", "b"), FilesLogic.senders(f).map { it.name })
    }

    @Test
    fun offlineFilteringAndSorting() {
        val a = item()
        val b = FilesLogic.parseItem(JSONObject("""{"id":"lib:2","title":"Alpha","sender":"Bank","year":2025,"date":"2025-01-01","size":10,"tags":["tax"]}"""))
        assertEquals(listOf("lib:2"), FilesLogic.filterLocal(listOf(a, b), "Bank", "2025", null).map { it.id })
        assertEquals(listOf("lib:12", "lib:2"), FilesLogic.filterLocal(listOf(a, b), null, null, "tax").map { it.id })
        assertEquals(listOf("lib:2", "lib:12"), FilesLogic.sortLocal(listOf(a, b), LibSort.TITLE, false).map { it.id })
        assertEquals(listOf("lib:12", "lib:2"), FilesLogic.sortLocal(listOf(a, b), LibSort.SIZE, true).map { it.id })
        assertTrue(FilesLogic.defaultDescending(LibSort.DATE))
        assertFalse(FilesLogic.defaultDescending(LibSort.TITLE))
    }

    @Test
    fun appsSearchMatchesLocally() {
        val a = item()
        assertEquals(listOf("lib:12"), FilesLogic.matchLocal(listOf(a), "insurer premium").map { it.id })
        assertTrue(FilesLogic.matchLocal(listOf(a), "zzz").isEmpty())
        assertTrue(FilesLogic.matchLocal(listOf(a), "  ").isEmpty())
    }

    @Test
    fun actionsFollowTheSource() {
        val letter = item()
        assertTrue(FilesLogic.actions(letter).open)
        assertTrue(FilesLogic.actions(letter).delete)
        val receipt = FilesLogic.parseItem(JSONObject("""{"id":"receipt:5","source":"receipt","title":"R","has_file":false}"""))
        val ra = FilesLogic.actions(receipt)
        assertFalse(ra.open || ra.ask || ra.rename || ra.move || ra.delete)
        val vault = FilesLogic.parseItem(JSONObject("""{"id":"vault:x","source":"vault","title":"V","locked":true,"has_file":true}"""))
        val va = FilesLogic.actions(vault)
        assertFalse(va.open || va.ask || va.move)
        assertTrue(va.rename)
    }

    @Test
    fun parseTagsTrimsAndDedupes() {
        assertEquals(listOf("a", "b"), FilesLogic.parseTags(" a, b ,a;; "))
        assertTrue(FilesLogic.parseTags("").isEmpty())
    }

    @Test
    fun papersBadgeLightsOnDeadlines() {
        val deadline = item()
        val unread = FilesLogic.parseItem(JSONObject("""{"id":"lib:3","title":"x","needs_attention":"Unread report"}"""))
        assertEquals(1, FilesLogic.deadlineCount(listOf(deadline, unread)))
        assertEquals(0, FilesLogic.deadlineCount(listOf(unread)))
        assertEquals(RowBadge.NEEDS_YOU, BadgeLogic.spaces(emptyMap(), 0, fileDeadlines = 1)[Spaces.PAPERS])
        assertNull(BadgeLogic.spaces(emptyMap(), 0, fileDeadlines = 0)[Spaces.PAPERS])
        // the existing sources still work
        assertEquals(RowBadge.NEEDS_YOU, BadgeLogic.spaces(mapOf(MorePage.PAPERWORK to RowBadge.NEEDS_YOU), 0)[Spaces.PAPERS])
    }

    @Test
    fun keepOfflineSkipsTheVaultAndUnknownIds() {
        val lib = item()
        val vault = lib.copy(id = "vault:1", source = "vault")
        val known = mapOf(lib.id to lib, vault.id to vault)
        val targets = FilesLogic.keepTargets(listOf(lib.id, vault.id, "nope"), known)
        assertEquals(listOf(lib.id), targets.map { it.id })
        assertFalse(FilesLogic.allKept(targets, emptySet()))
        assertTrue(FilesLogic.allKept(targets, setOf(lib.id)))
        assertFalse(FilesLogic.allKept(emptyList(), setOf(lib.id)))
    }

    @Test
    fun keptFilesAreStoredListedAndRemoved() { kotlinx.coroutines.runBlocking {
        val dir = java.nio.file.Files.createTempDirectory("kept").toFile()
        val k = io.github.jarvis.companion.files.KeptFiles(dir)
        assertNull(k.fileFor("lib:1"))
        k.keep("lib:1", "a.pdf") { it.writeText("x") }
        assertEquals(setOf("lib:1"), io.github.jarvis.companion.files.KeptFiles(dir).ids())
        assertEquals("x", k.fileFor("lib:1")!!.readText())
        k.remove("lib:1")
        assertTrue(k.ids().isEmpty())
        dir.deleteRecursively()
        }
    }
}
