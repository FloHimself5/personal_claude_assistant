package io.github.jarvis.companion

import io.github.jarvis.companion.data.Strings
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
}
