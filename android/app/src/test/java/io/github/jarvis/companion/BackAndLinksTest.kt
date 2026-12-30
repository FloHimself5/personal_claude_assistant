package io.github.jarvis.companion

import io.github.jarvis.companion.data.Strings
import io.github.jarvis.companion.data.RecipeDraftLogic
import io.github.jarvis.companion.ui.RecipeAddUi
import io.github.jarvis.companion.ui.StockStep
import io.github.jarvis.companion.ui.StockTakeUi
import io.github.jarvis.companion.ui.front.DraftBox
import io.github.jarvis.companion.ui.front.TalkPanel
import io.github.jarvis.companion.vault.VaultFiles
import io.github.jarvis.companion.vault.VaultPhase
import org.json.JSONObject
import io.github.jarvis.companion.ui.AddStep
import io.github.jarvis.companion.ui.EntryPoints
import io.github.jarvis.companion.ui.OPEN_PREFIX
import io.github.jarvis.companion.ui.RecipeAddController
import io.github.jarvis.companion.ui.Sections
import io.github.jarvis.companion.ui.front.FrontPages
import io.github.jarvis.companion.ui.front.TalkLogic
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** What links and notifications open, and what Back does inside "Add recipe". */
class BackAndLinksTest {
    @Test fun aLinkWithAnUnknownNameIsNotAPage() {
        assertFalse(EntryPoints.known("foo"))
        assertFalse(EntryPoints.known(""))
        (Sections.ALL.map { it.id } + listOf(Sections.MORE, "settings", "connections", "update", "language", "space_household", FrontPages.ALL_APPS, FrontPages.SETTINGS))
            .forEach { assertTrue(it, EntryPoints.known(it)) }
    }

    @Test fun aNotificationOpensThePageItNames() {
        assertEquals(OPEN_PREFIX + "post", EntryPoints.noticeGoTo("post"))
        assertEquals(OPEN_PREFIX + "paperwork", EntryPoints.noticeGoTo("paperwork"))
        assertEquals(OPEN_PREFIX + "interests", EntryPoints.noticeGoTo("interests"))
        assertEquals(OPEN_PREFIX + "connections/calendar", EntryPoints.noticeGoTo("jarvis://open/connections/calendar"))
        assertEquals("recipes", EntryPoints.noticeGoTo("recipes"))
        listOf("", "chat", "route", "task:7", "something").forEach { assertNull(it, EntryPoints.noticeGoTo(it)) }
    }

    @Test fun aPageNeverReplacesWhatIsTypedInTheChat() {
        assertEquals("Explain chat", TalkLogic.join("", "Explain chat"))
        assertEquals("half a sentence\nExplain chat", TalkLogic.join("half a sentence ", "Explain chat"))
        assertEquals("same", TalkLogic.join("same", "same"))
    }

    @Test fun backInAddRecipeGoesToTheChoiceAndThenOut() {
        val c = RecipeAddController(CoroutineScope(Dispatchers.Unconfined), { null }, Strings { _, _ -> "" }, {})
        c.open()
        c.choose(AddStep.Manual)
        c.back()
        assertEquals(AddStep.Choose, c.state.value.step)
        c.back()
        assertEquals(AddStep.Closed, c.state.value.step)
    }

    private fun draft(title: String) = RecipeDraftLogic.parse(JSONObject("""{"draft":{"id":"d1","title":"$title","servings":2,"lines":[],"steps":[]}}"""))

    @Test fun onlyEditsTheServerDoesNotHaveAreAskedAbout() {
        val ui = RecipeAddUi(AddStep.Working).arrived(draft("Soup"))
        assertEquals(AddStep.Review, ui.step)
        assertFalse(ui.edited)
        val changed = ui.copy(draft = draft("Stew"))
        assertTrue(changed.edited)
        assertFalse(changed.stored(draft("Stew")).edited)
    }

    @Test fun aSheetClosedWhileReadingStaysClosedAndTheFailureIsSaid() {
        val closed = RecipeAddUi()
        assertEquals(closed, closed.arrived(draft("Soup")))
        assertEquals(RecipeAddUi(toast = "no"), closed.failed(AddStep.Link, "no"))
        assertEquals(AddStep.Link, RecipeAddUi(AddStep.Working).failed(AddStep.Link, "no").step)

        val stock = StockTakeUi()
        assertEquals(stock, stock.answered(StockStep.Analyzing) { copy(step = StockStep.Review) })
        assertEquals(StockTakeUi(toast = "no"), stock.failed(StockStep.Analyzing, StockStep.Setup, "no"))
        assertEquals(StockStep.Review, StockTakeUi(StockStep.Analyzing).answered(StockStep.Analyzing) { copy(step = StockStep.Review) }.step)
    }

    @Test fun wordsPutIntoTheBoxDoNotReplaceOwnOnesAndGoAgainWhenUntouched() {
        val own = DraftBox().type("half a sentence")
        val offered = own.offer("milk")
        assertEquals("half a sentence\nmilk", offered.text)
        assertEquals("half a sentence", offered.closed().text)
        assertEquals("half a sentence\nmilk and eggs", offered.type("half a sentence\nmilk and eggs").closed().text)
        assertEquals("half a sentence\nbread", offered.offer("bread").text)
        assertEquals("", DraftBox().offer("milk").closed().text)
    }

    @Test fun theTextBoxClosesOnlyWhenASectionIsLeft() {
        assertTrue(TalkLogic.closesOnReturn(was = true, now = false, TalkPanel.TYPE))
        assertFalse(TalkLogic.closesOnReturn(was = false, now = false, TalkPanel.TYPE)) // turned, or opened with the box
        assertFalse(TalkLogic.closesOnReturn(was = true, now = false, TalkPanel.ANSWER))
    }

    @Test fun aVaultPhotoGoesWhenTheVaultIsLocked() {
        assertTrue(VaultFiles.mustWipe(VaultPhase.LOCKED))
        assertFalse(VaultFiles.mustWipe(VaultPhase.UNLOCKED))
        assertFalse(VaultFiles.mustWipe(VaultPhase.LOADING))
    }

    @Test fun theDashboardIsNotOfferedToRoleUser() {
        assertFalse(Sections.available("dashboard", emptyMap(), hasDashboard = true, admin = false))
        assertTrue(Sections.available("dashboard", emptyMap(), hasDashboard = true, admin = true))
    }
}
