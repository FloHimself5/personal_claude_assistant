package io.github.jarvis.companion.connections

import android.Manifest
import android.content.ContentUris
import android.content.ContentValues
import android.content.Context
import android.content.pm.PackageManager
import android.graphics.Color
import android.provider.CalendarContract
import androidx.core.content.ContextCompat
import io.github.jarvis.companion.location.Uploader
import org.json.JSONArray
import org.json.JSONObject
import java.time.ZoneId

/** What the user shares from the phone calendar (P01-P03). Everything is off until switched on. */
class CalendarPrefs(ctx: Context) {
    private val p = ctx.getSharedPreferences("calendar_share", Context.MODE_PRIVATE)

    var selected: Set<String>
        get() = p.getStringSet("selected", emptySet())!!.toSet()
        set(v) = p.edit().putStringSet("selected", v).apply()
    var window: CalWindow
        get() = CalWindow.of(p.getInt("past", -1).takeIf { it >= 0 }, p.getInt("future", -1).takeIf { it >= 0 })
        set(v) = p.edit().putInt("past", v.pastDays).putInt("future", v.futureDays).apply()
    var notes: Boolean
        get() = p.getBoolean("notes", false)
        set(v) = p.edit().putBoolean("notes", v).apply()
    var attendees: Boolean
        get() = p.getBoolean("attendees", false)
        set(v) = p.edit().putBoolean("attendees", v).apply()
    var lastShared: Set<String>
        get() = p.getStringSet("last_shared", emptySet())!!.toSet()
        set(v) = p.edit().putStringSet("last_shared", v).apply()
    var lastSyncMs: Long
        get() = p.getLong("last_ms", 0)
        set(v) = p.edit().putLong("last_ms", v).apply()
    var lastSummary: String?
        get() = p.getString("last_summary", null)
        set(v) = p.edit().putString("last_summary", v).apply()

    fun clear() = p.edit().clear().apply()
}

object PhoneCalendar {
    fun canRead(ctx: Context) = ContextCompat.checkSelfPermission(ctx, Manifest.permission.READ_CALENDAR) == PackageManager.PERMISSION_GRANTED
    fun canWrite(ctx: Context) = ContextCompat.checkSelfPermission(ctx, Manifest.permission.WRITE_CALENDAR) == PackageManager.PERMISSION_GRANTED

    /** Every calendar on the phone. */
    fun list(ctx: Context): List<DeviceCal> {
        if (!canRead(ctx)) return emptyList()
        val out = mutableListOf<DeviceCal>()
        ctx.contentResolver.query(
            CalendarContract.Calendars.CONTENT_URI,
            arrayOf(CalendarContract.Calendars._ID, CalendarContract.Calendars.CALENDAR_DISPLAY_NAME, CalendarContract.Calendars.CALENDAR_COLOR, CalendarContract.Calendars.ACCOUNT_NAME),
            null, null, CalendarContract.Calendars.ACCOUNT_NAME,
        )?.use { c ->
            while (c.moveToNext()) {
                out += DeviceCal(c.getLong(0).toString(), c.getString(1).orEmpty(), "#%06X".format(c.getInt(2) and 0xFFFFFF), c.getString(3).orEmpty())
            }
        }
        return out
    }

    /** Reads the shared calendars' events and posts them (`POST /calendar/sync`). Returns a short summary. */
    suspend fun sync(ctx: Context, zone: ZoneId = ZoneId.systemDefault()): Result<String> {
        val api = Uploader.api(ctx) ?: return Result.failure(IllegalStateException("nicht gekoppelt"))
        val prefs = CalendarPrefs(ctx)
        if (!canRead(ctx)) return Result.failure(IllegalStateException("Kalenderzugriff fehlt"))
        val shared = CalLogic.shared(list(ctx), prefs.selected)
        val removed = CalLogic.removed(prefs.lastShared, shared)
        if (shared.isEmpty() && removed.isEmpty()) return Result.success("nichts freigegeben")
        val now = System.currentTimeMillis()
        val win = prefs.window
        val cals = JSONArray()
        var count = 0
        for (cal in shared) {
            val events = JSONArray()
            readInstances(ctx, cal.id, win, now, zone, prefs).forEach { events.put(it); count++ }
            cals.put(JSONObject().put("id", cal.id).put("name", cal.name).put("color", cal.color).put("account", cal.account).put("events", events))
        }
        return try {
            api.calendarSync(CalLogic.syncBody(cals, win, removed))
            prefs.lastShared = shared.map { it.id }.toSet()
            prefs.lastSyncMs = now
            val summary = "$count Termine"
            prefs.lastSummary = summary
            Result.success(summary)
        } catch (e: Exception) {
            Result.failure(e)
        }
    }

    private fun readInstances(ctx: Context, calId: String, win: CalWindow, now: Long, zone: ZoneId, prefs: CalendarPrefs): List<JSONObject> {
        val b = CalendarContract.Instances.CONTENT_URI.buildUpon()
        ContentUris.appendId(b, win.startMs(now, zone))
        ContentUris.appendId(b, win.endMs(now, zone))
        val out = mutableListOf<JSONObject>()
        ctx.contentResolver.query(
            b.build(),
            arrayOf(
                CalendarContract.Instances.EVENT_ID, CalendarContract.Instances.TITLE, CalendarContract.Instances.BEGIN,
                CalendarContract.Instances.END, CalendarContract.Instances.ALL_DAY, CalendarContract.Instances.EVENT_LOCATION,
                CalendarContract.Instances.DESCRIPTION,
            ),
            "${CalendarContract.Instances.CALENDAR_ID} = ?", arrayOf(calId), CalendarContract.Instances.BEGIN,
        )?.use { c ->
            while (c.moveToNext()) {
                val allDay = c.getInt(4) == 1
                val begin = c.getLong(2)
                val end = c.getLong(3)
                if (!allDay && !win.overlaps(begin, end, now, zone)) continue
                val (s, e) = CalLogic.times(begin, end, allDay, zone)
                val o = JSONObject().put("id", "${c.getLong(0)}:$begin").put("start", s).put("end", e).put("all_day", allDay)
                    .put("title", c.getString(1).orEmpty())
                c.getString(5)?.takeIf { it.isNotBlank() }?.let { o.put("location", it) }
                if (prefs.notes) c.getString(6)?.takeIf { it.isNotBlank() }?.let { o.put("notes", it) }
                if (prefs.attendees) o.put("attendees", attendees(ctx, c.getLong(0)))
                out += o
            }
        }
        return out
    }

    private fun attendees(ctx: Context, eventId: Long): JSONArray {
        val a = JSONArray()
        ctx.contentResolver.query(
            CalendarContract.Attendees.CONTENT_URI,
            arrayOf(CalendarContract.Attendees.ATTENDEE_NAME, CalendarContract.Attendees.ATTENDEE_EMAIL),
            "${CalendarContract.Attendees.EVENT_ID} = ?", arrayOf(eventId.toString()), null,
        )?.use { c ->
            while (c.moveToNext()) (c.getString(0)?.takeIf { it.isNotBlank() } ?: c.getString(1))?.let { a.put(it) }
        }
        return a
    }

    /** `calendar.write`: insert, update or delete in the target calendar. Returns the ack result. */
    fun write(ctx: Context, p: JSONObject, zone: ZoneId = ZoneId.systemDefault()): JSONObject {
        if (!canWrite(ctx)) return JSONObject().put("ok", false).put("error", "Kalender-Schreibzugriff fehlt")
        val calId = p.optString("calendar_id")
        if (calId !in CalendarPrefs(ctx).selected) return JSONObject().put("ok", false).put("error", "Kalender ist nicht freigegeben")
        val cr = ctx.contentResolver
        return when (val op = p.optString("op")) {
            "create" -> {
                val ev = p.optJSONObject("event") ?: return fail("event fehlt")
                val allDay = ev.optBoolean("all_day")
                val v = ContentValues().apply {
                    put(CalendarContract.Events.CALENDAR_ID, calId.toLong())
                    put(CalendarContract.Events.TITLE, ev.optString("title"))
                    put(CalendarContract.Events.DTSTART, CalLogic.parseMs(ev.getString("start"), zone, allDay))
                    put(CalendarContract.Events.DTEND, CalLogic.parseMs(ev.getString("end"), zone, allDay))
                    put(CalendarContract.Events.ALL_DAY, if (allDay) 1 else 0)
                    put(CalendarContract.Events.EVENT_TIMEZONE, if (allDay) "UTC" else zone.id)
                    ev.optString("location").takeIf { it.isNotEmpty() }?.let { put(CalendarContract.Events.EVENT_LOCATION, it) }
                }
                val uri = cr.insert(CalendarContract.Events.CONTENT_URI, v) ?: return fail("Termin nicht angelegt")
                JSONObject().put("ok", true).put("event_id", ContentUris.parseId(uri).toString())
            }
            "update" -> {
                val id = p.optString("event_id").substringBefore(':').toLongOrNull() ?: return fail("event_id fehlt")
                val patch = p.optJSONObject("patch") ?: return fail("patch fehlt")
                val v = ContentValues()
                if (patch.has("title")) v.put(CalendarContract.Events.TITLE, patch.getString("title"))
                if (patch.has("location")) v.put(CalendarContract.Events.EVENT_LOCATION, patch.getString("location"))
                if (patch.has("start")) v.put(CalendarContract.Events.DTSTART, CalLogic.parseMs(patch.getString("start"), zone))
                if (patch.has("end")) v.put(CalendarContract.Events.DTEND, CalLogic.parseMs(patch.getString("end"), zone))
                if (v.size() == 0) return fail("nichts zu ändern")
                val n = cr.update(ContentUris.withAppendedId(CalendarContract.Events.CONTENT_URI, id), v, null, null)
                if (n > 0) JSONObject().put("ok", true).put("event_id", id.toString()) else fail("Termin nicht gefunden")
            }
            "delete" -> {
                val id = p.optString("event_id").substringBefore(':').toLongOrNull() ?: return fail("event_id fehlt")
                val n = cr.delete(ContentUris.withAppendedId(CalendarContract.Events.CONTENT_URI, id), null, null)
                if (n > 0) JSONObject().put("ok", true).put("event_id", id.toString()) else fail("Termin nicht gefunden")
            }
            else -> fail("unbekannte Operation: $op")
        }
    }

    private fun fail(msg: String) = JSONObject().put("ok", false).put("error", msg)
}
