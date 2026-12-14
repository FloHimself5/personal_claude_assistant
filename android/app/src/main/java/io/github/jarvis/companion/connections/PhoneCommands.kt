package io.github.jarvis.companion.connections

import android.Manifest
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Notification
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.media.AudioManager
import android.media.session.MediaController
import android.media.session.MediaSessionManager
import android.media.session.PlaybackState
import android.net.Uri
import android.provider.ContactsContract
import android.service.notification.NotificationListenerService
import android.util.Log
import androidx.core.app.NotificationManagerCompat
import androidx.core.content.ContextCompat
import io.github.jarvis.companion.location.Uploader
import io.github.jarvis.companion.notify.AppVisibility
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.launch
import org.json.JSONArray
import org.json.JSONObject

/** Needed only so Android lets us read the active media sessions (Benachrichtigungszugriff). Reads no notifications. */
class JarvisNotificationListener : NotificationListenerService()

/** Runs server commands (SSE `command` event + `GET /commands`) and acks them; unknown ones get an error ack. */
object CommandRunner {
    private const val TAG = "JarvisCommands"
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private val seen = SeenIds()

    fun onEvent(ctx: Context, data: String) {
        val cmd = runCatching { CommandDispatch.parse(JSONObject(data)) }.getOrNull() ?: return
        launch(ctx.applicationContext, cmd)
    }

    /** On every event-stream connect: run what queued up while the phone was offline. */
    fun catchUp(ctx: Context) {
        val app = ctx.applicationContext
        val api = Uploader.api(app) ?: return
        scope.launch {
            val cmds = runCatching { CommandDispatch.parseList(api.commands()) }.getOrDefault(emptyList())
            cmds.forEach { launch(app, it) }
        }
    }

    private fun launch(app: Context, cmd: Command) {
        if (!seen.firstTime(cmd.id)) return
        scope.launch {
            val api = Uploader.api(app) ?: return@launch seen.forget(cmd.id)
            val result = CommandDispatch.run(cmd, handlers(app))
            try {
                api.ack(cmd.id, result)
            } catch (e: Exception) {
                Log.i(TAG, "ack failed for ${cmd.type}: ${e.message}")
                seen.forget(cmd.id) // retried on the next connect
            }
        }
    }

    fun handlers(ctx: Context): Map<String, suspend (JSONObject) -> JSONObject> = mapOf(
        "calendar.write" to { p ->
            PhoneCalendar.write(ctx, p).also { if (it.optBoolean("ok")) CalendarWork.syncNow(ctx) }
        },
        "calendar.refresh" to { _ ->
            val r = PhoneCalendar.sync(ctx)
            JSONObject().put("ok", r.isSuccess).apply { r.exceptionOrNull()?.let { put("error", it.message) } }
        },
        "contacts.lookup" to { p -> Contacts.lookup(ctx, p.optString("name")) },
        "contacts.birthdays" to { _ -> Contacts.birthdays(ctx) },
        "contacts.emails" to { _ -> Contacts.emails(ctx) },
        // find my phone: loud alarm-stream ring, acked once it rings; refused for other devices / by others when off
        "phone.ring" to { p -> PhoneRing.handleRing(ctx, p) },
        "phone.ring_stop" to { p -> PhoneRing.handleStop(ctx, p) },
        "media.control" to { p -> Media.control(ctx, p.optString("action")) },
        "media.now_playing" to { _ -> Media.nowPlaying(ctx) },
        "media.open" to { p -> Media.open(ctx, p.optString("uri")) },
        // settings from chat (allow-listed in AppSettings; the ack carries the new value)
        "settings.set" to { p -> io.github.jarvis.companion.settings.AppSettings.set(p, io.github.jarvis.companion.settings.PrefsBackend(ctx)) },
        "settings.get" to { p -> io.github.jarvis.companion.settings.AppSettings.get(p, io.github.jarvis.companion.settings.PrefsBackend(ctx)) },
    )
}

object Contacts {
    fun canRead(ctx: Context) = ContextCompat.checkSelfPermission(ctx, Manifest.permission.READ_CONTACTS) == PackageManager.PERMISSION_GRANTED

    /** Only the matches (max 5), only what Jarvis asked for; nothing is stored here or on the server. */
    fun lookup(ctx: Context, name: String): JSONObject {
        if (!canRead(ctx)) return JSONObject().put("ok", false).put("error", "Kontaktzugriff fehlt")
        if (name.isBlank()) return JSONObject().put("ok", false).put("error", "name fehlt")
        val cr = ctx.contentResolver
        val out = JSONArray()
        cr.query(
            ContactsContract.Contacts.CONTENT_URI, arrayOf(ContactsContract.Contacts._ID, ContactsContract.Contacts.DISPLAY_NAME),
            "${ContactsContract.Contacts.DISPLAY_NAME} LIKE ?", arrayOf("%${name.trim()}%"), ContactsContract.Contacts.DISPLAY_NAME,
        )?.use { c ->
            while (c.moveToNext() && out.length() < 5) {
                val id = c.getLong(0).toString()
                val o = JSONObject().put("name", c.getString(1).orEmpty())
                o.put("phones", column(ctx, ContactsContract.CommonDataKinds.Phone.CONTENT_URI, ContactsContract.CommonDataKinds.Phone.CONTACT_ID, ContactsContract.CommonDataKinds.Phone.NUMBER, id))
                o.put("emails", column(ctx, ContactsContract.CommonDataKinds.Email.CONTENT_URI, ContactsContract.CommonDataKinds.Email.CONTACT_ID, ContactsContract.CommonDataKinds.Email.ADDRESS, id))
                data(ctx, id, ContactsContract.CommonDataKinds.StructuredPostal.CONTENT_ITEM_TYPE, ContactsContract.CommonDataKinds.StructuredPostal.FORMATTED_ADDRESS)?.let { o.put("address", it) }
                data(ctx, id, ContactsContract.CommonDataKinds.Organization.CONTENT_ITEM_TYPE, ContactsContract.CommonDataKinds.Organization.COMPANY)?.let { o.put("organization", it) }
                birthday(ctx, id)?.let { o.put("birthday", it) }
                out.put(o)
            }
        }
        return JSONObject().put("ok", true).put("contacts", out)
    }

    /** Only the e-mail addresses (max 5000), so mail triage can treat these senders as known; stored hashed. */
    fun emails(ctx: Context): JSONObject {
        if (!canRead(ctx)) return JSONObject().put("ok", false).put("error", "Kontaktzugriff fehlt")
        val out = JSONArray()
        ctx.contentResolver.query(
            ContactsContract.CommonDataKinds.Email.CONTENT_URI, arrayOf(ContactsContract.CommonDataKinds.Email.ADDRESS), null, null, null,
        )?.use { c ->
            while (c.moveToNext() && out.length() < 5000) c.getString(0)?.trim()?.takeIf { "@" in it }?.let { out.put(it) }
        }
        return JSONObject().put("ok", true).put("emails", out)
    }

    /** Name and birthday only, for contacts that have one (max 1000); the server keeps them locally. */
    fun birthdays(ctx: Context): JSONObject {
        if (!canRead(ctx)) return JSONObject().put("ok", false).put("error", "Kontaktzugriff fehlt")
        val out = JSONArray()
        ctx.contentResolver.query(
            ContactsContract.Data.CONTENT_URI, arrayOf(ContactsContract.Data.DISPLAY_NAME, ContactsContract.CommonDataKinds.Event.START_DATE),
            "${ContactsContract.Data.MIMETYPE} = ? AND ${ContactsContract.CommonDataKinds.Event.TYPE} = ?", arrayOf(ContactsContract.CommonDataKinds.Event.CONTENT_ITEM_TYPE, ContactsContract.CommonDataKinds.Event.TYPE_BIRTHDAY.toString()), null,
        )?.use { c ->
            while (c.moveToNext() && out.length() < 1000) {
                val name = c.getString(0).orEmpty()
                val day = c.getString(1).orEmpty()
                if (name.isNotBlank() && day.isNotBlank()) out.put(JSONObject().put("name", name).put("birthday", day))
            }
        }
        return JSONObject().put("ok", true).put("contacts", out)
    }

    private fun column(ctx: Context, uri: Uri, idCol: String, col: String, id: String): JSONArray {
        val a = JSONArray()
        ctx.contentResolver.query(uri, arrayOf(col), "$idCol = ?", arrayOf(id), null)?.use { while (it.moveToNext()) it.getString(0)?.let(a::put) }
        return a
    }

    private fun data(ctx: Context, id: String, mime: String, col: String): String? =
        ctx.contentResolver.query(
            ContactsContract.Data.CONTENT_URI, arrayOf(col),
            "${ContactsContract.Data.CONTACT_ID} = ? AND ${ContactsContract.Data.MIMETYPE} = ?", arrayOf(id, mime), null,
        )?.use { if (it.moveToFirst()) it.getString(0)?.takeIf { s -> s.isNotBlank() } else null }

    private fun birthday(ctx: Context, id: String): String? =
        ctx.contentResolver.query(
            ContactsContract.Data.CONTENT_URI, arrayOf(ContactsContract.CommonDataKinds.Event.START_DATE),
            "${ContactsContract.Data.CONTACT_ID} = ? AND ${ContactsContract.Data.MIMETYPE} = ? AND ${ContactsContract.CommonDataKinds.Event.TYPE} = ?",
            arrayOf(id, ContactsContract.CommonDataKinds.Event.CONTENT_ITEM_TYPE, ContactsContract.CommonDataKinds.Event.TYPE_BIRTHDAY.toString()), null,
        )?.use { if (it.moveToFirst()) it.getString(0) else null }
}

object Media {
    fun listenerEnabled(ctx: Context): Boolean = ctx.packageName in NotificationManagerCompat.getEnabledListenerPackages(ctx)

    private fun controllers(ctx: Context): List<MediaController>? = try {
        ctx.getSystemService(MediaSessionManager::class.java)
            .getActiveSessions(ComponentName(ctx, JarvisNotificationListener::class.java))
    } catch (e: SecurityException) {
        null
    }

    private fun pick(list: List<MediaController>) =
        list.firstOrNull { it.playbackState?.state == PlaybackState.STATE_PLAYING } ?: list.firstOrNull()

    private fun noAccess() = JSONObject().put("ok", false).put("error", "Benachrichtigungszugriff fehlt")

    fun control(ctx: Context, action: String): JSONObject {
        val list = controllers(ctx) ?: return noAccess()
        val c = pick(list) ?: return JSONObject().put("ok", false).put("error", "Es läuft nichts")
        val t = c.transportControls
        when (action) {
            "play" -> t.play()
            "pause" -> t.pause()
            "next" -> t.skipToNext()
            "previous" -> t.skipToPrevious()
            "volume_up" -> c.adjustVolume(AudioManager.ADJUST_RAISE, 0)
            "volume_down" -> c.adjustVolume(AudioManager.ADJUST_LOWER, 0)
            else -> return JSONObject().put("ok", false).put("error", "unknown action: $action")
        }
        return JSONObject().put("ok", true)
    }

    fun nowPlaying(ctx: Context): JSONObject {
        val list = controllers(ctx) ?: return noAccess()
        val c = pick(list) ?: return JSONObject().put("ok", true).put("playing", false)
        val m = c.metadata
        val label = runCatching { ctx.packageManager.getApplicationLabel(ctx.packageManager.getApplicationInfo(c.packageName, 0)).toString() }.getOrDefault(c.packageName)
        return JSONObject().put("ok", true).put("playing", c.playbackState?.state == PlaybackState.STATE_PLAYING).put("app", label).apply {
            m?.getString(android.media.MediaMetadata.METADATA_KEY_TITLE)?.let { put("title", it) }
            (m?.getString(android.media.MediaMetadata.METADATA_KEY_ARTIST) ?: m?.getString(android.media.MediaMetadata.METADATA_KEY_ALBUM_ARTIST))?.let { put("artist", it) }
        }
    }

    /** Opens a playlist link (`spotify:...` or https). From the background Android blocks activity starts: a tap-to-open notification then. */
    fun open(ctx: Context, uri: String): JSONObject {
        val u = Uri.parse(uri)
        if (uri.isBlank() || u.scheme.isNullOrEmpty()) return JSONObject().put("ok", false).put("error", "uri fehlt")
        val i = Intent(Intent.ACTION_VIEW, u).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        if (i.resolveActivity(ctx.packageManager) == null) return JSONObject().put("ok", false).put("error", "keine App für diesen Link")
        if (AppVisibility.appVisible) {
            ctx.startActivity(i)
        } else {
            val nm = ctx.getSystemService(NotificationManager::class.java)
            nm.createNotificationChannel(NotificationChannel("media_open", "Musik öffnen", NotificationManager.IMPORTANCE_HIGH))
            val pi = PendingIntent.getActivity(ctx, uri.hashCode(), i, PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
            nm.notify(
                0x4d4f,
                Notification.Builder(ctx, "media_open").setSmallIcon(android.R.drawable.ic_media_play).setContentTitle(io.github.jarvis.companion.ui.AppLocale.wrap(ctx).getString(io.github.jarvis.companion.R.string.nf_music_open))
                    .setContentText(io.github.jarvis.companion.ui.AppLocale.wrap(ctx).getString(io.github.jarvis.companion.R.string.nf_music_open_sub)).setContentIntent(pi).setAutoCancel(true).build(),
            )
        }
        return JSONObject().put("ok", true)
    }
}
