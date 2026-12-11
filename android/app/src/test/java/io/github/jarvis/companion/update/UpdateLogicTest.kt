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

    @Test fun snoozeAndHash() {
        assertTrue(UpdateLogic.snoozed(500, 400))
        assertFalse(UpdateLogic.snoozed(500, 500))
        assertTrue(UpdateLogic.sha256Matches("AB12", "ab12"))
        assertFalse(UpdateLogic.sha256Matches("", ""))
    }

    @Test fun unavailableIsNull() {
        assertNull(UpdateLogic.parse(org.json.JSONObject("""{"available": false}""")))
    }
}
