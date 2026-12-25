package io.github.jarvis.companion.data

import org.json.JSONArray
import org.json.JSONObject

/**
 * The requests behind the queued ops, without any screen: the app's flush and [OutboxWorker] send the same thing. Every
 * op here is safe to repeat. What the other person deleted meanwhile (404) counts as sent for a tick or a delete; an edit
 * of it is refused, so the text stays in the sync list.
 */
object OpSender {
    /** What the worker can send while the app is closed (workouts, plans, reviews and interests need the app). */
    val KINDS = setOf(
        QueuedOp.CHAT, QueuedOp.REPLY, QueuedOp.REMIND, QueuedOp.NOTE, QueuedOp.SHOPPING, QueuedOp.SHOP_EDIT, QueuedOp.TODO, QueuedOp.NOTE_EDIT,
        QueuedOp.LIST, QueuedOp.LIST_EDIT, QueuedOp.CHAT_DELETE, QueuedOp.MAIL_ARCHIVE, QueuedOp.IDEA, QueuedOp.JOURNAL, QueuedOp.EXPENSE, QueuedOp.CAPTURE,
    )

    /** Sends [op]; the server's answer when the page can use it. */
    suspend fun send(a: Api, op: QueuedOp): JSONObject? {
        when (op.kind) {
            QueuedOp.CHAT, QueuedOp.REPLY, QueuedOp.REMIND -> chat(a, op)
            QueuedOp.NOTE -> a.noteAdd(op.text, op.id)
            QueuedOp.CHAT_DELETE -> a.chatDelete(op.text)
            QueuedOp.EXPENSE -> a.moneyAdd(JSONObject(op.text))
            QueuedOp.IDEA -> a.ideaAdd(JSONObject(op.text).getString("text"), op.id)
            QueuedOp.SHOPPING -> return shopAdd(a, op)
            QueuedOp.SHOP_EDIT -> return shopEdit(a, JSONObject(op.text))
            QueuedOp.TODO -> return todo(a, JSONObject(op.text))
            QueuedOp.LIST -> list(a, JSONObject(op.text))
            QueuedOp.LIST_EDIT -> listEdit(a, JSONObject(op.text))
            QueuedOp.NOTE_EDIT -> noteEdit(a, JSONObject(op.text))
            QueuedOp.JOURNAL -> JSONObject(op.text).let { a.journalPut(it.getString("day"), it.getString("text"), it.opt("base") ?: "") }
            QueuedOp.MAIL_ARCHIVE -> JSONObject(op.text).let { o ->
                val ids = o.getJSONArray("ids")
                a.mailArchive((0 until ids.length()).map(ids::getInt), o.optBoolean("mark_read"))
            }
            else -> throw ApiException(400, "unknown kind")
        }
        return null
    }

    /** A chat message, a reply typed into a notification or its "tomorrow" button; its own time goes along. */
    suspend fun chat(a: Api, op: QueuedOp): Message {
        if (op.kind == QueuedOp.CHAT) return a.chat(op.text, op.id, at = op.ts / 1000)
        val o = JSONObject(op.text)
        return a.chat(o.optString("text"), op.id, o.optString("reply_to").ifEmpty { null }, op.ts / 1000)
    }

    private suspend fun gone(vararg codes: Int = intArrayOf(404), block: suspend () -> JSONObject?): JSONObject? = try {
        block()
    } catch (e: ApiException) {
        if (e.code !in codes) throw e
        null
    }

    // --- shopping ---

    private suspend fun shopAdd(a: Api, op: QueuedOp): JSONObject {
        val item = JSONObject(op.text)
        val bought = item.remove(ShoppingOffline.BOUGHT) == true
        val r = a.json("POST", "/kitchen/shopping", JSONObject().put("action", "add").put("items", JSONArray().put(item)).put("client_id", op.id))
        val id = if (bought) ShoppingOffline.rowToTick(r, item.optString("name"), op.tried) else null
        return if (id == null) r else shopAction(a, ShoppingOffline.CHECK, id)
    }

    /** Tick or delete by id; "not found" means someone was faster. */
    private suspend fun shopAction(a: Api, action: String, id: Int): JSONObject =
        gone { a.json("POST", "/kitchen/shopping", JSONObject().put("action", action).put("id", id)) } ?: a.json("GET", "/kitchen/shopping")

    private suspend fun shopEdit(a: Api, o: JSONObject): JSONObject {
        val action = o.optString("action")
        if (action != ShoppingOffline.CANCEL) return shopAction(a, action, o.optInt("id"))
        // 400: a server up to 0.8.9 cannot cancel; the item is then on the list again and can be deleted there
        return gone(400) { a.json("POST", "/kitchen/shopping", JSONObject().put("action", action).put("client_id", o.optString("client_id"))) }
            ?: a.json("GET", "/kitchen/shopping")
    }

    // --- todos ---

    /** The answer is the server's new list (null for an op that needs no refresh). */
    private suspend fun todo(a: Api, op: JSONObject): JSONObject? {
        val id = op.optInt("id")
        return when (op.optString("op")) {
            TodosLogic.ADD, TodosLogic.QUICK -> todoAdd(a, op)
            TodosLogic.CANCEL -> try {
                a.json("DELETE", "/todos/by-client/${op.optString("client_id")}")
            } catch (e: ApiException) {
                if (e.code != 404 && e.code != 405) throw e // a server up to 0.8.9 cannot cancel
                a.json("GET", "/todos")
            }
            TodosLogic.EDIT -> a.json("PATCH", "/todos/$id", TodosLogic.editBody(op))
            TodosLogic.DONE -> gone { a.json("PATCH", "/todos/$id", JSONObject().put("done", true)) }
            TodosLogic.DEL -> gone { a.json("DELETE", "/todos/$id") }
            TodosLogic.SNOOZE, TodosLogic.ARCHIVE -> gone { a.json("PATCH", "/todos/$id", TodosLogic.patchBody(op)) }
            TodosLogic.RESCHEDULE, TodosLogic.ACCEPT, TodosLogic.DROP -> gone { a.json("POST", "/todos/$id/${op.optString("op")}", TodosLogic.postBody(op)) }
            else -> null
        }
    }

    private suspend fun todoAdd(a: Api, op: JSONObject): JSONObject {
        val text = op.optString("text")
        val project = if (op.has("project")) op.optString("project") else null
        fun JSONObject.withId() = apply {
            op.optString("client_id").ifEmpty { null }?.let { put("client_id", it) }
            op.optLong("at").takeIf { it > 0 }?.let { put("at", it) }
        }
        return if (op.optString("op") == TodosLogic.QUICK) {
            if (project == null || TodosLogic.hashable(project)) {
                a.json("POST", "/todos/quick", JSONObject().put("text", TodosLogic.quickText(text, project)).withId())
            } else a.json("POST", "/todos", TodosLogic.addBody(text, null, project).withId())
        } else {
            a.json("POST", "/todos", TodosLogic.addBody(text, op.optString("due").ifEmpty { null }, project, op.optString("priority", "none"), op.optString("repeat", "none"), op.optString("remind_at").ifEmpty { null }).withId())
        }
    }

    // --- lists ---

    private suspend fun list(a: Api, o: JSONObject) {
        val ref = o.optString("ref")
        val done = if (o.has("done")) o.optBoolean("done") else null
        val cid = o.optString("cid")
        if (cid.isNotEmpty()) a.listItemUpsert(ref, cid, o.optString("text").ifEmpty { null }, done)
        else if (done != null) a.listItemDone(ref, o.optInt("item_id"), done)
    }

    private suspend fun listEdit(a: Api, o: JSONObject) {
        val ref = o.optString("ref")
        when (o.optString("op")) {
            "cancel" -> {
                // an upsert without a text finds the item if its add arrived, and is refused if it did not
                val id = try {
                    a.listItemUpsert(ref, o.optString("cid"), null, null)
                } catch (e: ApiException) {
                    if (OfflineLogic.verdict(e) != OfflineLogic.Verdict.REFUSED) throw e
                    null
                }
                if (id != null) gone(400, 404) { a.listItemDelete(ref, id); null }
            }
            // 400: how the server says that this list has no such item
            "delete" -> gone(400, 404) { a.listItemDelete(ref, o.optInt("item_id")); null }
            "order" -> gone { a.listOrder(ref, o.optJSONArray("items")?.let { x -> (0 until x.length()).map { x.getInt(it) } }.orEmpty()); null }
            "archive" -> gone { a.listPatch(ref, JSONObject().put("archived", o.optBoolean("on"))); null }
            "text" -> a.listItemText(ref, o.optInt("item_id"), o.optString("text"))
            "rename" -> a.listPatch(ref, JSONObject().put("name", o.optString("name")))
            "share" -> a.listShare(ref, o.optBoolean("on")) // owner only: a 403 stays as "refused" for Retry / Discard
        }
    }

    // --- notes ---

    private suspend fun noteEdit(a: Api, o: JSONObject) {
        val id = o.getInt("id")
        when (o.getString("op")) {
            "pin" -> gone { a.notePin(id, o.getBoolean("pinned")); null }
            "edit" -> a.noteEdit(id, o.getString("text"))
            "delete" -> gone { a.noteDelete(id); null }
        }
    }
}
