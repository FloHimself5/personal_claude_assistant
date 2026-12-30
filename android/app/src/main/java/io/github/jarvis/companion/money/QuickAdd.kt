package io.github.jarvis.companion.money

import io.github.jarvis.companion.ui.kit.rememberDiscardAsk
import androidx.activity.compose.BackHandler
import android.content.Context
import android.content.Intent
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import io.github.jarvis.companion.R
import io.github.jarvis.companion.capture.CaptureOutbox
import io.github.jarvis.companion.data.QueuedOp
import io.github.jarvis.companion.data.BackgroundSends
import io.github.jarvis.companion.data.MoneyFormat
import io.github.jarvis.companion.location.Uploader
import io.github.jarvis.companion.ui.CompanionTheme
import io.github.jarvis.companion.ui.Jarvis
import io.github.jarvis.companion.ui.MonoLabel
import io.github.jarvis.companion.ui.Pill
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import org.json.JSONObject
import java.time.LocalDate
import java.util.UUID
import io.github.jarvis.companion.ui.kit.TextField

/** Pure rules of the quick-add dialog (unit-tested). */
object QuickAddLogic {
    /** "23,40" / "23.4" / "1.234,50" -> cents; null when blank, zero, negative or not a number. */
    fun parseCents(text: String): Long? {
        var t = text.trim().replace(" ", "").replace("€", "")
        if (t.isEmpty()) return null
        if (t.contains(',') && t.contains('.')) t = if (t.lastIndexOf(',') > t.lastIndexOf('.')) t.replace(".", "").replace(',', '.') else t.replace(",", "")
        else t = t.replace(',', '.')
        val v = t.toBigDecimalOrNull() ?: return null
        val cents = v.movePointRight(2).setScale(0, java.math.RoundingMode.HALF_UP).toLong()
        return cents.takeIf { it > 0 }
    }

    fun canSave(amount: String, description: String) = parseCents(amount) != null && description.isNotBlank()

    /** The `POST /money/entries` body; [uuid] makes a retry a no-op, [source] is "tile" or "kitchen". */
    fun body(description: String, cents: Long, date: LocalDate, category: String?, source: String, uuid: String = UUID.randomUUID().toString()): JSONObject =
        JSONObject().put("uuid", uuid).put("description", description.trim()).put("amount_cents", cents).put("date", date.toString()).put("source", source)
            .apply { category?.let { put("category", it) } }

    /** "Add 23.40 € groceries?" text parts. */
    fun offerAmount(cents: Long, currency: String) = MoneyFormat.cents(cents, currency)
}

/**
 * The small add-expense dialog: amount + what, saved to the shared ledger (the server picks the category from the text).
 * Opened from the quick-settings tile and the home-screen widget button.
 */
class QuickAddActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContent { CompanionTheme { QuickAddSheet(onClose = { finish() }) } }
    }

    companion object {
        fun intent(ctx: Context) = Intent(ctx, QuickAddActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP)
    }
}

@Composable
private fun QuickAddSheet(onClose: () -> Unit) {
    val ctx = LocalContext.current
    val scope = rememberCoroutineScope()
    var amount by rememberSaveable { mutableStateOf("") }
    var what by rememberSaveable { mutableStateOf("") }
    val id = rememberSaveable { UUID.randomUUID().toString() } // one per sheet: a second Save after a lost answer books nothing twice
    var later by remember { mutableStateOf(false) }
    var busy by remember { mutableStateOf(false) }
    var done by remember { mutableStateOf(false) }
    var error by remember { mutableStateOf<String?>(null) }
    val notPaired = stringResource(R.string.cap_not_paired)
    val failed = stringResource(R.string.qa_failed)

    fun save() {
        val cents = QuickAddLogic.parseCents(amount) ?: return
        if (!QuickAddLogic.canSave(amount, what) || busy) return
        val api = Uploader.api(ctx)
        if (api == null) { error = notPaired; return }
        busy = true
        error = null
        scope.launch {
            val body = QuickAddLogic.body(what, cents, LocalDate.now(), null, "tile", id)
            when (val r = BackgroundSends.save(ctx, api, QueuedOp(id, QueuedOp.EXPENSE, body.toString(), System.currentTimeMillis()))) {
                is CaptureOutbox.Outcome.Filed -> done = true
                CaptureOutbox.Outcome.Later -> { later = true; done = true }
                is CaptureOutbox.Outcome.Refused -> error = failed + " " + r.message
            }
            busy = false
        }
    }
    LaunchedEffect(done) { if (done) { delay(if (later) 3_000 else 1_200); onClose() } }

    val typed = !done && (amount.isNotBlank() || what.isNotBlank())
    val leave = rememberDiscardAsk(typed, onClose)
    if (typed) BackHandler(onBack = leave)
    Box(Modifier.fillMaxSize().background(Color(0x99000000)).clickable(onClick = leave)) {
        Column(
            Modifier.align(Alignment.BottomCenter).fillMaxWidth().imePadding().navigationBarsPadding()
                .background(Jarvis.Panel, androidx.compose.foundation.shape.RoundedCornerShape(topStart = 20.dp, topEnd = 20.dp))
                .clickable(enabled = false) {}
                .padding(16.dp),
            verticalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            MonoLabel(stringResource(R.string.qa_title))
            if (done) {
                Text(stringResource(if (later) R.string.cap_later else R.string.qa_saved), color = if (later) Jarvis.Accent else Jarvis.Ok)
            } else {
                TextField(
                    amount, { amount = it.take(12) }, Modifier.fillMaxWidth(), singleLine = true,
                    label = { Text(stringResource(R.string.qa_amount)) },
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Decimal, imeAction = ImeAction.Next),
                )
                TextField(
                    what, { what = it.take(80) }, Modifier.fillMaxWidth(), singleLine = true,
                    label = { Text(stringResource(R.string.qa_what)) },
                    keyboardOptions = KeyboardOptions(imeAction = ImeAction.Send),
                    keyboardActions = KeyboardActions(onSend = { save() }),
                )
                Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                    Pill(stringResource(if (busy) R.string.qa_saving else R.string.qa_save), strong = true, enabled = QuickAddLogic.canSave(amount, what) && !busy) { save() }
                }
            }
            error?.let { Text(it, color = Jarvis.Error, style = androidx.compose.material3.MaterialTheme.typography.bodySmall) }
        }
    }
}
