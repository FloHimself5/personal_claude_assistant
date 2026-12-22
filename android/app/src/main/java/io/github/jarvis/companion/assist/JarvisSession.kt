package io.github.jarvis.companion.assist

import android.content.Context
import android.content.Intent
import android.graphics.Color
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.service.voice.VoiceInteractionSession
import android.service.voice.VoiceInteractionSessionService
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import androidx.core.content.ContextCompat
import io.github.jarvis.companion.MainActivity
import io.github.jarvis.companion.R
import io.github.jarvis.companion.device.DeviceActionRunner
import io.github.jarvis.companion.ui.appStrings
import io.github.jarvis.companion.widget.AskPhase
import io.github.jarvis.companion.widget.AskService
import io.github.jarvis.companion.widget.AskState
import io.github.jarvis.companion.widget.AskStore

class JarvisSessionService : VoiceInteractionSessionService() {
    override fun onNewSession(args: Bundle?): VoiceInteractionSession = JarvisSession(this)
}

/**
 * The assistant overlay: a compact "Jarvis Core" card at the bottom that starts push-to-talk at once (it reuses the
 * Ask widget's [AskService]: record, upload, stream the answer) and mirrors its [AskState]. Plain views, because a
 * session window has no activity lifecycle for Compose.
 */
class JarvisSession(private val ctx: Context) : VoiceInteractionSession(ctx) {
    private val handler = Handler(Looper.getMainLooper())
    private lateinit var headline: TextView
    private lateinit var body: TextView
    private lateinit var note: TextView
    private lateinit var orb: View
    private lateinit var send: TextView
    private lateinit var again: TextView
    private lateinit var permission: TextView
    private var polling = false
    private var actionNote = ""

    private val tick = object : Runnable {
        override fun run() {
            if (!polling) return
            render()
            handler.postDelayed(this, POLL_MS)
        }
    }

    override fun onCreateContentView(): View {
        fun dp(v: Int) = (v * ctx.resources.displayMetrics.density).toInt()
        fun pill(label: String, strong: Boolean, onClick: () -> Unit) = TextView(ctx).apply {
            text = label
            setTextColor(TEXT)
            textSize = 14f
            setPadding(dp(14), dp(8), dp(14), dp(8))
            background = GradientDrawable().apply {
                cornerRadius = dp(20).toFloat()
                setStroke(dp(1), BORDER)
                setColor(if (strong) 0x214CC9F0 else Color.TRANSPARENT)
            }
            setOnClickListener { onClick() }
        }
        val s = ctx.appStrings()
        orb = View(ctx).apply {
            background = GradientDrawable().apply { shape = GradientDrawable.OVAL; setColor(ACCENT) }
        }
        headline = TextView(ctx).apply { setTextColor(ACCENT); textSize = 12f; typeface = Typeface.MONOSPACE }
        body = TextView(ctx).apply { setTextColor(TEXT); textSize = 16f; setTextIsSelectable(false) }
        note = TextView(ctx).apply { setTextColor(OK); textSize = 13f; visibility = View.GONE }
        permission = pill(s.get(R.string.talk_open_app), true) { openApp(MainActivity.ACTION_MEMO) }
        send = pill(s.get(R.string.ui_send), true) { ctx.startService(AskService.intent(ctx, AskService.ACTION_STOP)) }
        again = pill(s.get(R.string.w_talk), false) { start() }
        val chat = pill(s.get(R.string.w_open_chat), false) { openApp(MainActivity.ACTION_ASK) }
        val close = pill("✕", false) { stop(cancel = true); hide() }

        val head = LinearLayout(ctx).apply {
            gravity = Gravity.CENTER_VERTICAL
            addView(orb, LinearLayout.LayoutParams(dp(10), dp(10)).apply { rightMargin = dp(8) })
            addView(headline, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
        }
        val buttons = LinearLayout(ctx).apply {
            gravity = Gravity.END
            listOf(permission, send, again, chat, close).forEach {
                addView(it, LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply { leftMargin = dp(8) })
            }
        }
        val scroll = ScrollView(ctx).apply { addView(body) }
        val card = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(16), dp(14), dp(16), dp(14))
            background = GradientDrawable().apply {
                setColor(PANEL)
                setStroke(dp(1), BORDER)
                cornerRadii = floatArrayOf(dp(20).toFloat(), dp(20).toFloat(), dp(20).toFloat(), dp(20).toFloat(), 0f, 0f, 0f, 0f)
            }
            addView(head)
            addView(scroll, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply { topMargin = dp(8); bottomMargin = dp(8) })
            addView(note)
            addView(buttons)
        }
        return FrameLayout(ctx).apply {
            setBackgroundColor(0x66000000)
            setOnClickListener { stop(cancel = false); hide() }
            addView(card, FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT, Gravity.BOTTOM))
            card.setOnClickListener { }
        }
    }

    override fun onShow(args: Bundle?, showFlags: Int) {
        super.onShow(args, showFlags)
        DeviceActionRunner.overlayShowing = true
        actionNote = ""
        start()
        polling = true
        handler.post(tick)
    }

    override fun onHide() {
        stop(cancel = false)
        super.onHide()
    }

    override fun onDestroy() {
        polling = false
        DeviceActionRunner.overlayShowing = false
        super.onDestroy()
    }

    /** Starts push-to-talk: a fresh round trip in the shared [AskService]. */
    private fun start() {
        actionNote = ""
        note.visibility = View.GONE
        if (!AskService.micGranted(ctx)) return
        AskStore.write(ctx, AskState())
        ContextCompat.startForegroundService(ctx, AskService.intent(ctx, AskService.ACTION_TOGGLE))
    }

    /** The overlay left the screen. A recording is dropped; an answer on its way still lands in the chat. */
    private fun stop(cancel: Boolean) {
        polling = false
        handler.removeCallbacks(tick)
        DeviceActionRunner.overlayShowing = false
        val st = AskStore.load(ctx)
        if (cancel || st.phase == AskPhase.LISTENING) ctx.startService(AskService.intent(ctx, AskService.ACTION_CANCEL))
    }

    private fun render() {
        val mic = AskService.micGranted(ctx)
        val m = AssistLogic.overlay(AskStore.load(ctx), System.currentTimeMillis(), mic, ctx.appStrings())
        headline.text = m.headline.uppercase()
        body.text = m.body
        send.visibility = if (m.canSend) View.VISIBLE else View.GONE
        again.visibility = if (m.canAskAgain) View.VISIBLE else View.GONE
        permission.visibility = if (m.needsMic) View.VISIBLE else View.GONE
        orb.alpha = if (m.listening) 0.5f + 0.5f * ((System.currentTimeMillis() / 400 % 2).toInt()) else 1f
        // device actions (timer, alarm) from the answer run here, with the assistant's own privileges
        for ((id, actions) in DeviceActionRunner.takePending()) {
            val ok = DeviceActionRunner.run(ctx, id, actions) { startAssistantActivity(it) }
            actionNote = actions.joinToString("\n") { it.summary } + if (ok) " ✓" else ""
        }
        note.text = actionNote
        note.visibility = if (actionNote.isEmpty()) View.GONE else View.VISIBLE
    }

    private fun openApp(action: String) {
        startAssistantActivity(Intent(ctx, MainActivity::class.java).setAction(action))
        stop(cancel = false)
        hide()
    }

    private companion object {
        const val POLL_MS = 350L
        val ACCENT = Color.parseColor("#4CC9F0")
        val TEXT = Color.parseColor("#D8F3FF")
        val OK = Color.parseColor("#5BE3A1")
        val PANEL = Color.parseColor("#0D1A24")
        val BORDER = 0x598CDCFF
    }
}
