package io.github.jarvis.companion

import io.github.jarvis.companion.data.InboxLogic
import io.github.jarvis.companion.data.parseMessage
import io.github.jarvis.companion.money.QuickAddLogic
import io.github.jarvis.companion.share.Destination
import io.github.jarvis.companion.share.ShareParser
import io.github.jarvis.companion.ui.KitchenOffer
import io.github.jarvis.companion.ui.Sections
import java.time.LocalDate
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** M21 inbox, M05 thumbs, M29 receipt / quick add / kitchen offer: the pure parts. */
class InboxTest {
    private val json = """{"count":2,"items":[
        {"id":"msg:5","kind":"approval","title":"Run X wants to send mail","body":"to a friend","open":"task:ab","actions":[
          {"label":"Allow","action_id":"Allow","message_id":"5"},{"label":"Deny","action_id":"Deny","message_id":"5"}]},
        {"id":"money:uncategorized","kind":"money","title":"2 expenses without a category","body":"","open":"money","actions":[]},
        {"kind":"digest","title":"no id"}]}"""

    @Test
    fun parsesItemsWithTheirOwnButtons() {
        val items = InboxLogic.parse(JSONObject(json))
        assertEquals(2, items.size) // the item without an id is dropped
        val a = items[0]
        assertEquals("approval", a.kind)
        assertEquals(listOf("Allow", "Deny"), a.actions.map { it.label })
        assertEquals("5", a.actions[0].messageId) // acting = POST /actions {message_id, action_id}, like the chat button
        assertEquals("Allow", a.actions[0].actionId)
        assertTrue(items[1].actions.isEmpty())
    }

    @Test
    fun answeredItemLeavesAtOnceAndEmptyParses() {
        val items = InboxLogic.parse(JSONObject(json))
        assertEquals(listOf("money:uncategorized"), InboxLogic.without(items, items[0]).map { it.id })
        assertTrue(InboxLogic.parse(JSONObject("""{"items":[],"count":0}""")).isEmpty())
        assertTrue(InboxLogic.parse(JSONObject("{}")).isEmpty())
    }

    @Test
    fun badgeAndTargets() {
        assertNull(InboxLogic.badge(0))
        assertEquals("3", InboxLogic.badge(3))
        assertEquals("9+", InboxLogic.badge(12))
        assertEquals("money", InboxLogic.target("money"))
        assertEquals("jarvis", InboxLogic.target("task:ab"))
        assertEquals("jarvis", InboxLogic.target("chat"))
        assertNull(InboxLogic.target(""))
        assertEquals(R.string.inbox_kind_other, InboxLogic.kindRes("something-new"))
        assertEquals("Nothing waiting", S.get(R.string.inbox_empty))
    }

    @Test
    fun inboxIsASectionThatCanBePinnedButIsNotPinnedByDefault() {
        assertTrue(Sections.byId(Sections.INBOX) != null)
        assertFalse(Sections.INBOX in Sections.DEFAULT_PINNED)
        assertTrue(Sections.available(Sections.INBOX, null, false))
        assertTrue(Sections.available(Sections.INBOX, mapOf("inbox" to true), false))
        assertFalse(Sections.available(Sections.INBOX, mapOf("inbox" to false), false))
    }

    @Test
    fun messageCarriesItsRating() {
        val m = parseMessage(JSONObject("""{"id":"7","role":"assistant","text":"hi","created":1.0,"rating":-1}"""))
        assertEquals(-1, m.rating)
        assertEquals(0, parseMessage(JSONObject("""{"id":"8","role":"assistant","text":"x","created":1.0}""")).rating)
    }

    @Test
    fun quickAddParsesAmountsAndBuildsTheBody() {
        assertEquals(2340L, QuickAddLogic.parseCents("23,40"))
        assertEquals(2340L, QuickAddLogic.parseCents("23.4"))
        assertEquals(123450L, QuickAddLogic.parseCents("1.234,50"))
        assertEquals(123450L, QuickAddLogic.parseCents("1,234.50 €"))
        assertNull(QuickAddLogic.parseCents(""))
        assertNull(QuickAddLogic.parseCents("0"))
        assertNull(QuickAddLogic.parseCents("-3"))
        assertNull(QuickAddLogic.parseCents("abc"))
        assertTrue(QuickAddLogic.canSave("5", "bread"))
        assertFalse(QuickAddLogic.canSave("5", "  "))
        val b = QuickAddLogic.body(" Bread ", 350, LocalDate.of(2026, 12, 11), null, "tile", "u-1")
        assertEquals("Bread", b.getString("description"))
        assertEquals(350, b.getLong("amount_cents"))
        assertEquals("2026-12-11", b.getString("date"))
        assertEquals("tile", b.getString("source"))
        assertEquals("u-1", b.getString("uuid"))
        assertFalse(b.has("category"))
    }

    @Test
    fun kitchenOffersAnExpenseOnlyWhenTheTripIsFinished() {
        assertTrue(KitchenOffer.tripFinished(1, 0))
        assertFalse(KitchenOffer.tripFinished(3, 2))
        assertFalse(KitchenOffer.tripFinished(0, 0))
    }

    @Test
    fun receiptShareAsksForAConfirmCard() {
        val text = ShareParser.message(Destination.RECEIPT, "", "")
        assertTrue(text.contains("receipt") && text.contains("confirm"))
        assertEquals("Add as expense", Destination.RECEIPT.label)
    }

    @Test
    fun swipeRightDismissesLeftSnoozesAndMenuOffersTheSameForEveryKind() {
        assertEquals(io.github.jarvis.companion.data.InboxChoice.Dismiss, InboxLogic.swipe(true))
        assertEquals(io.github.jarvis.companion.data.InboxChoice.Snooze("tomorrow"), InboxLogic.swipe(false))
        val menu = InboxLogic.menu()
        val snoozes = menu.filterIsInstance<io.github.jarvis.companion.data.InboxChoice.Snooze>().map { it.whenValue }
        assertEquals(listOf("later_today", "tomorrow", "next_week"), snoozes)
        assertTrue(io.github.jarvis.companion.data.InboxChoice.PickDate in menu && io.github.jarvis.companion.data.InboxChoice.Dismiss in menu)
    }

    @Test
    fun parsesSnoozedItemsAndOpenAction() {
        val o = JSONObject("""{"items":[{"id":"money:settle:EUR:bob","kind":"money","title":"Settle","open":"money","open_action":"settle"}],
            "snoozed":[{"id":"paperwork:1","kind":"paperwork","title":"Pay","until":1797000000.5}]}""")
        val all = InboxLogic.parseAll(o)
        assertEquals("settle", all.items[0].openAction)
        assertEquals(io.github.jarvis.companion.R.string.inbox_settle_now, InboxLogic.openRes(all.items[0].openAction))
        assertEquals(1797000000L, all.snoozed[0].until)
        assertEquals("open", all.snoozed[0].openAction)
        assertTrue(InboxLogic.withoutSnoozed(all.snoozed, "paperwork:1").isEmpty())
    }

    @Test
    fun datePickerValueBecomesAnIsoDay() {
        assertEquals("2026-12-24", InboxLogic.dateWhen(1_798_070_400_000L))
    }
}
