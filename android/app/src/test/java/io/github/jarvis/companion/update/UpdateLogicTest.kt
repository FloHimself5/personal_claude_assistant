package io.github.jarvis.companion.update

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class UpdateLogicTest {
    @Test fun newerOnlyWhenHigherCode() {
        val i = UpdateInfo("0.4.4", 27, 10, "ab")
        assertTrue(UpdateLogic.isNewer(i, 26))
        assertFalse(UpdateLogic.isNewer(i, 27))
        assertFalse(UpdateLogic.isNewer(null, 1))
    }

    @Test fun checkEverySixHours() {
        assertFalse(UpdateLogic.checkDue(1_000, 1_000 + UpdateLogic.CHECK_EVERY_MS - 1))
        assertTrue(UpdateLogic.checkDue(1_000, 1_000 + UpdateLogic.CHECK_EVERY_MS))
    }

    @Test fun laterHidesThisVersionForGoodButNotTheNext() {
        val i = UpdateInfo("0.4.4", 27, 10, "ab")
        assertFalse(UpdateLogic.hidden(0, i))
        assertTrue(UpdateLogic.hidden(27, i))
        assertFalse(UpdateLogic.hidden(27, i.copy(versionCode = 28)))
        assertFalse(UpdateLogic.hidden(27, null))
    }

    @Test fun whatsNewInTheAppsLanguage() {
        val base = """"version": "0.9.0", "versionCode": 90, "size": 5, "sha256": "ab""""
        val i = UpdateLogic.parse(org.json.JSONObject("""{$base, "notes": {"en": "Lists", "de": "Listen"}, "min_server": "0.9.0"}"""))!!
        assertEquals("Listen", i.news("de"))
        assertEquals("Lists", i.news("fr"))
        assertNull(UpdateLogic.parse(org.json.JSONObject("{$base}"))!!.news("en")) // an older server
        assertNull(UpdateLogic.parse(org.json.JSONObject("""{$base, "notes": "x"}"""))!!.news("en"))
    }

    @Test fun linkForAnotherPhoneKeepsTheCodeOutOfTheRequest() {
        val l = UpdateLogic.downloadLink("https://h.example/", "/api/v1/app/get", "ABCD2345")
        assertEquals("https://h.example/api/v1/app/get#ABCD2345", l)
        assertEquals("/api/v1/app/get", java.net.URI(l).path)
    }

    @Test fun onlyOurOwnAppFromTheSameSignerIsInstalled() {
        val own = setOf("aa")
        assertTrue(UpdateLogic.sameApp("our.app", setOf("aa"), "our.app", own))
        assertFalse(UpdateLogic.sameApp("other.app", setOf("aa"), "our.app", own))
        assertFalse(UpdateLogic.sameApp("our.app", setOf("bb"), "our.app", own))
        assertFalse(UpdateLogic.sameApp("our.app", setOf("aa", "bb"), "our.app", own))
        assertFalse(UpdateLogic.sameApp(null, emptySet(), "our.app", own)) // not an APK
        assertFalse(UpdateLogic.sameApp("our.app", emptySet(), "our.app", emptySet())) // nothing to compare
    }

    @Test fun theInstallSessionIsBoundToOurPackageAndTheFileIsCheckedFirst() {
        val dir = java.io.File("src/main/java/io/github/jarvis/companion/update")
        assertTrue(java.io.File(dir, "ApkInstaller.kt").readText().contains("params.setAppPackageName(ctx.packageName)"))
        val c = java.io.File(dir, "UpdateController.kt").readText()
        val check = c.indexOf("ApkInstaller.isOurs(app, file)")
        assertTrue(check > 0 && check < c.indexOf("ApkInstaller.install(app, file)"))
    }

    @Test fun hash() {
        assertTrue(UpdateLogic.sha256Matches("AB12", "ab12"))
        assertFalse(UpdateLogic.sha256Matches("", ""))
    }

    @Test fun unavailableIsNull() {
        assertNull(UpdateLogic.parse(org.json.JSONObject("""{"available": false}""")))
    }
}
