package io.github.jarvis.companion.connections

import org.json.JSONArray
import org.json.JSONObject
import java.time.Instant
import java.time.LocalDate
import java.time.LocalDateTime
import java.time.OffsetDateTime
import java.time.ZoneId
import java.time.ZoneOffset

/** Pure logic of the Verbindungen screens: status parsing, calendar window/defaults, commands, coach, mail. */

enum class Chip(val label: String) { ON("Verbunden"), BASIC("Eingeschränkt"), NEEDS_ACTION("Aktion nötig"), OFF("Aus") }

data class ConnStatus(
    val state: String,
    val source: String?,
    val lastSync: String?,
    val lastSummary: String?,
    val settings: JSONObject,
) {
    /** Chip from the server state, downgraded to "Aktion nötig" when the phone permission is missing. */
    fun chip(permissionOk: Boolean = true): Chip = when {
        !permissionOk && state != "off" -> Chip.NEEDS_ACTION
        state == "on" -> Chip.ON
        state == "basic" -> Chip.BASIC
        state == "needs_action" -> Chip.NEEDS_ACTION
        else -> Chip.OFF
    }
}

object ConnLogic {
    val SERVICES = listOf("calendar", "health", "location", "music", "contacts", "hue", "home", "mail", "driving")

    fun parse(root: JSONObject): Map<String, ConnStatus> {
        val all = root.optJSONObject("connections") ?: return emptyMap()
        return all.keys().asSequence().associateWith { k ->
            val o = all.getJSONObject(k)
            ConnStatus(
                o.optString("state", "off"),
                o.optString("source").takeIf { it.isNotEmpty() && it != "null" },
                o.optString("last_sync").takeIf { it.isNotEmpty() && it != "null" },
                o.optString("last_sent_summary").takeIf { it.isNotEmpty() && it != "null" },
                o.optJSONObject("settings") ?: JSONObject(),
            )
        }
    }

    /** "Schätzung ohne Live-Verkehr" when the server reports driving without a key. */
    fun drivingNote(s: ConnStatus?): String? =
        if (s != null && s.state != "off" && !s.settings.optBoolean("live_traffic", false)) "Schätzung ohne Live-Verkehr" else null
}

// ---- calendar ------------------------------------------------------------------------------------

data class DeviceCal(val id: String, val name: String, val color: String, val account: String)

data class CalWindow(val pastDays: Int, val futureDays: Int) {
    companion object {
        val PAST = listOf(0, 1, 7)
        val FUTURE = listOf(7, 30, 90)
        val DEFAULT = CalWindow(1, 30)

        /** Snaps to the allowed choices so a stale value never widens the window. */
        fun of(past: Int?, future: Int?) = CalWindow(
            PAST.firstOrNull { it == past } ?: DEFAULT.pastDays,
            FUTURE.firstOrNull { it == future } ?: DEFAULT.futureDays,
        )
    }

    fun startMs(now: Long, zone: ZoneId): Long =
        Instant.ofEpochMilli(now).atZone(zone).toLocalDate().minusDays(pastDays.toLong()).atStartOfDay(zone).toInstant().toEpochMilli()

    fun endMs(now: Long, zone: ZoneId): Long =
        Instant.ofEpochMilli(now).atZone(zone).toLocalDate().plusDays(futureDays + 1L).atStartOfDay(zone).toInstant().toEpochMilli()

    /** True when [startMs, endMs) overlaps the window. */
    fun overlaps(startMs: Long, endMs: Long, now: Long, zone: ZoneId): Boolean =
        startMs < endMs(now, zone) && maxOf(endMs, startMs + 1) > startMs(now, zone)
}

object CalLogic {
    /** P01: nothing is shared until the user switches the calendar on; calendars that appear later stay off. */
    fun shared(all: List<DeviceCal>, selected: Set<String>): List<DeviceCal> = all.filter { it.id in selected }

    fun isOn(id: String, selected: Set<String>) = id in selected

    /** Calendars the server still holds but are no longer shared (switched off or deleted on the phone). */
    fun removed(previouslyShared: Set<String>, nowShared: List<DeviceCal>): List<String> =
        (previouslyShared - nowShared.map { it.id }.toSet()).sorted()

    /** Start/end strings for the sync body: all-day events are dates (UTC, end exclusive), others ISO with offset. */
    fun times(startMs: Long, endMs: Long, allDay: Boolean, zone: ZoneId): Pair<String, String> =
        if (allDay) {
            Instant.ofEpochMilli(startMs).atZone(ZoneOffset.UTC).toLocalDate().toString() to
                Instant.ofEpochMilli(endMs).atZone(ZoneOffset.UTC).toLocalDate().toString()
        } else {
            Instant.ofEpochMilli(startMs).atZone(zone).toOffsetDateTime().toString() to
                Instant.ofEpochMilli(endMs).atZone(zone).toOffsetDateTime().toString()
        }

    /** ISO string from the server (offset, local or date) to epoch ms; dates mean the start of that day in [zone]. */
    fun parseMs(iso: String, zone: ZoneId, allDay: Boolean = false): Long = when {
        iso.length == 10 -> LocalDate.parse(iso).atStartOfDay(if (allDay) ZoneOffset.UTC else zone).toInstant().toEpochMilli()
        iso.endsWith("Z") || iso.lastIndexOf('+') > 10 || iso.lastIndexOf('-') > 10 -> OffsetDateTime.parse(iso).toInstant().toEpochMilli()
        else -> LocalDateTime.parse(iso).atZone(zone).toInstant().toEpochMilli()
    }

    fun syncBody(calendars: JSONArray, window: CalWindow, removed: List<String>): JSONObject =
        JSONObject().put("calendars", calendars)
            .put("window", JSONObject().put("past_days", window.pastDays).put("future_days", window.futureDays))
            .put("removed", JSONArray(removed))
}

// ---- commands ------------------------------------------------------------------------------------

data class Command(val id: String, val type: String, val payload: JSONObject)

object CommandDispatch {
    fun parse(o: JSONObject): Command? {
        val id = o.optString("id").takeIf { it.isNotEmpty() } ?: return null
        val type = o.optString("type").takeIf { it.isNotEmpty() } ?: return null
        return Command(id, type, o.optJSONObject("payload") ?: JSONObject())
    }

    fun parseList(o: JSONObject): List<Command> {
        val a = o.optJSONArray("commands") ?: return emptyList()
        return (0 until a.length()).mapNotNull { a.optJSONObject(it)?.let(::parse) }
    }

    /** The ack `result`: the handler's answer, `{ok:false,error}` for an unknown type or a failure. */
    suspend fun run(cmd: Command, handlers: Map<String, suspend (JSONObject) -> JSONObject>): JSONObject {
        val h = handlers[cmd.type] ?: return JSONObject().put("ok", false).put("error", "unknown command: ${cmd.type}")
        return try {
            h(cmd.payload)
        } catch (e: Exception) {
            JSONObject().put("ok", false).put("error", e.message ?: e.javaClass.simpleName)
        }
    }
}

/** The same command can arrive on two event streams and again from GET /commands: run each id once. */
class SeenIds(private val max: Int = 200) {
    private val ids = LinkedHashSet<String>()

    @Synchronized
    fun firstTime(id: String): Boolean {
        if (!ids.add(id)) return false
        if (ids.size > max) ids.remove(ids.first())
        return true
    }

    @Synchronized
    fun forget(id: String) {
        ids.remove(id)
    }
}

// ---- notification access coach (F01) -------------------------------------------------------------

data class CoachStep(val title: String, val hint: String, val done: Boolean)

object Coach {
    /** Restricted settings exist for sideloaded apps from Android 13 (API 33). */
    fun needsRestrictedStep(sdk: Int) = sdk >= 33

    fun brandHint(manufacturer: String): String = when (manufacturer.lowercase()) {
        "samsung" -> "Samsung: Einstellungen > Apps > Jarvis, dann oben rechts auf die drei Punkte."
        "xiaomi", "redmi", "poco" -> "Xiaomi: Einstellungen > Apps > Apps verwalten > Jarvis, dann oben rechts auf die drei Punkte."
        "google" -> "Pixel: Einstellungen > Apps > Jarvis, dann oben rechts auf die drei Punkte."
        "oneplus", "oppo", "realme" -> "Einstellungen > Apps > App-Verwaltung > Jarvis, dann oben rechts auf die drei Punkte."
        else -> "Einstellungen > Apps > Jarvis, dann oben rechts auf die drei Punkte."
    }

    fun steps(sdk: Int, manufacturer: String, openedInfo: Boolean, allowed: Boolean, listenerOn: Boolean): List<CoachStep> = buildList {
        if (needsRestrictedStep(sdk)) {
            add(CoachStep("App-Info öffnen", brandHint(manufacturer), openedInfo || allowed || listenerOn))
            add(CoachStep("\"Eingeschränkte Einstellungen zulassen\" wählen", "Der Eintrag steht im Menü mit den drei Punkten. Erscheint er nicht, zuerst Schritt 3 versuchen und hierher zurückkehren.", allowed || listenerOn))
        }
        add(CoachStep("Benachrichtigungszugriff für Jarvis einschalten", "Jarvis liest nur, was gerade abgespielt wird, keine Benachrichtigungstexte.", listenerOn))
    }

    fun complete(steps: List<CoachStep>) = steps.all { it.done }
}

// ---- mail wizard (M01) ---------------------------------------------------------------------------

data class MailProvider(val id: String, val label: String, val steps: List<String>, val link: String?, val needsHost: Boolean = false)

object MailProviders {
    val ALL = listOf(
        MailProvider(
            "gmail", "Gmail",
            listOf("Zwei-Schritt-Bestätigung im Google-Konto einschalten.", "Seite \"App-Passwörter\" öffnen, Namen \"Jarvis\" eingeben, Erstellen.", "Das 16-stellige Passwort ohne Leerzeichen hier einfügen."),
            "https://myaccount.google.com/apppasswords",
        ),
        MailProvider(
            "icloud", "iCloud",
            listOf("Anmelden bei account.apple.com, Bereich \"Anmeldung und Sicherheit\".", "\"App-spezifische Passwörter\" > Neues erstellen, Name \"Jarvis\".", "Das Passwort (Format abcd-efgh-ijkl-mnop) hier einfügen. Benutzer ist deine Apple-ID."),
            "https://account.apple.com/account/manage",
        ),
        MailProvider(
            "gmx", "GMX",
            listOf("Im Postfach: Einstellungen > POP3/IMAP-Abruf > IMAP-Zugriff erlauben.", "Falls Zwei-Faktor aktiv ist: Sicherheit > Anwendungsspezifisches Passwort anlegen.", "Passwort hier einfügen."),
            "https://hilfe.gmx.net/pop-imap/einschalten.html",
        ),
        MailProvider(
            "webde", "WEB.DE",
            listOf("Im Postfach: Einstellungen > POP3/IMAP-Abruf > IMAP-Zugriff erlauben.", "Falls Zwei-Faktor aktiv ist: Sicherheit > Anwendungsspezifisches Passwort anlegen.", "Passwort hier einfügen."),
            "https://hilfe.web.de/pop-imap/einschalten.html",
        ),
        MailProvider(
            "posteo", "Posteo",
            listOf("Einstellungen > Mein Konto > Zugangsdaten > Anwendungspasswort anlegen.", "Zugriff \"E-Mail\" wählen, Name \"Jarvis\".", "Passwort hier einfügen."),
            "https://posteo.de/en/account",
        ),
        MailProvider(
            "mailbox.org", "mailbox.org",
            listOf("Im Konto: Sicherheit > App-Passwörter > Neues Passwort erstellen.", "Name \"Jarvis\", Zugriff nur auf E-Mail.", "Passwort hier einfügen."),
            "https://login.mailbox.org",
        ),
        MailProvider("other", "Anderer Anbieter (IMAP)", listOf("Server und Port deines Anbieters eintragen (meist 993).", "Wenn möglich ein App-Passwort statt des Hauptpassworts verwenden."), null, needsHost = true),
    )

    fun byId(id: String) = ALL.firstOrNull { it.id == id }

    /** Body for POST /connections/mail. */
    fun body(provider: MailProvider, user: String, password: String, host: String, port: String): JSONObject =
        JSONObject().put("provider", provider.id).put("user", user.trim()).put("app_password", password.replace(" ", "")).apply {
            if (provider.needsHost) put("host", host.trim()).put("port", port.trim().toIntOrNull() ?: 993)
        }

    fun valid(provider: MailProvider, user: String, password: String, host: String) =
        user.isNotBlank() && password.isNotBlank() && (!provider.needsHost || host.isNotBlank())
}

// ---- onboarding (O01) ----------------------------------------------------------------------------

object Onboarding {
    val ITEMS = listOf("calendar" to "Kalender", "health" to "Gesundheit", "location" to "Orte", "notifications" to "Benachrichtigungen")

    /** Items still open and ticked, in checklist order. */
    fun toConnect(ticked: Set<String>, alreadyOk: Set<String>): List<String> =
        ITEMS.map { it.first }.filter { it in ticked && it !in alreadyOk }

    fun buttonLabel(n: Int) = if (n == 0) "Weiter" else "$n verbinden"
}

// ---- Hue pairing (H01) ---------------------------------------------------------------------------

object HueLogic {
    fun text(state: String, secondsLeft: Int, error: String?): String = when (state) {
        "searching" -> "Bridge wird gesucht..."
        "waiting_button" -> "Drücke den Knopf auf der Bridge ($secondsLeft s)"
        "paired" -> "Gekoppelt. Die Lichter sind jetzt verbunden."
        "timeout" -> "Zeit abgelaufen. Nochmal versuchen und den Knopf rechtzeitig drücken."
        "failed" -> "Fehlgeschlagen" + (error?.let { ": $it" } ?: "")
        else -> ""
    }

    fun finished(state: String) = state in setOf("paired", "timeout", "failed")
}
