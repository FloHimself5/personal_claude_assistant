package io.github.jarvis.companion

import io.github.jarvis.companion.data.CardRow
import io.github.jarvis.companion.data.ChatListLogic
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class ChatListLogicTest {
    private val rows = (1..8).map { CardRow("t$it", action = "todo.done:$it") }

    @Test fun collapsedShowsFirstFive() {
        assertEquals(5, ChatListLogic.visible(rows, 5, false).size)
        assertEquals(3, ChatListLogic.hiddenCount(rows, 5))
    }

    @Test fun expandedShowsAll() {
        assertEquals(8, ChatListLogic.visible(rows, 5, true).size)
    }

    @Test fun zeroMeansNoCollapse() {
        assertEquals(8, ChatListLogic.visible(rows, 0, false).size)
        assertEquals(0, ChatListLogic.hiddenCount(rows, 0))
    }

    @Test fun parsesTodoAction() {
        assertEquals(12, ChatListLogic.todoId("todo.done:12"))
        assertNull(ChatListLogic.todoId("mail.done:3"))
        assertNull(ChatListLogic.todoId(""))
    }

    @Test fun showAllToggleState() {
        var expanded = false
        assertEquals(5, ChatListLogic.visible(rows, 5, expanded).size)
        expanded = ChatListLogic.toggled(expanded)
        assertEquals(8, ChatListLogic.visible(rows, 5, expanded).size)
        expanded = ChatListLogic.toggled(expanded)
        assertEquals(5, ChatListLogic.visible(rows, 5, expanded).size)
    }

    @Test fun tickedRowsLeaveTheList() {
        val left = ChatListLogic.remaining(rows, setOf("todo.done:1", "todo.done:2"))
        assertEquals(6, left.size)
        assertEquals(3, ChatListLogic.hiddenCount(left, 5) + 2)
    }

    @Test fun shopAndUnknownActions() {
        assertEquals(7, ChatListLogic.shopId("shop.done:7"))
        assertNull(ChatListLogic.shopId("todo.done:7"))
        assertEquals(true, ChatListLogic.hasDone("shop.done:7"))
        assertEquals(false, ChatListLogic.hasDone("mail.done:7"))
        assertEquals(false, ChatListLogic.hasDone(""))
    }
}
