package io.github.jarvis.companion.ui

import android.provider.Settings
import androidx.compose.foundation.background
import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.clickable
import androidx.compose.foundation.combinedClickable
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxScope
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.material3.Icon
import androidx.compose.ui.graphics.compositeOver
import androidx.compose.ui.graphics.isSpecified
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.semantics.selected
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextOverflow
import androidx.lifecycle.compose.LifecycleResumeEffect
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Shapes
import androidx.compose.material3.Text
import androidx.compose.material3.Typography
import androidx.compose.material3.ColorScheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.SideEffect
import androidx.compose.runtime.remember
import androidx.compose.runtime.compositionLocalOf
import androidx.compose.runtime.staticCompositionLocalOf
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Shape
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalView
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.Font
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.em
import androidx.compose.ui.unit.sp
import io.github.jarvis.companion.R

/** "Jarvis Core" design tokens. Colours follow [Appearance] (accent and light/dark); everything visual lives here. */
object Jarvis {
    private val p get() = Appearance.palette
    val BgTop get() = Color(p.bgTop)
    val BgBottom get() = Color(p.bgBottom)
    val Text get() = Color(p.text)
    val TextMuted get() = Color(p.textMuted)
    val Accent get() = Color(p.accent)
    val OnAccent get() = Color(p.onAccent)
    val Glow get() = Color(p.glow)
    val Surface get() = Color(p.surface)
    val SurfaceStrong get() = Color(p.surfaceStrong)
    val Border get() = Color(p.border)
    val BorderSoft get() = Color(p.borderSoft)
    val Panel get() = Color(p.panel) // opaque surface for menus, dialogs, sheets
    val Warn get() = Color(p.warn)
    val Ok get() = Color(p.ok)
    val Error get() = Color(p.error)

    /** Switched on: lit rooms, running things (amber, like [Warn]); [OnOn] is the text on it. */
    val On get() = Color(p.on)
    val OnOn get() = Color(p.onOn)
    val AccentDim get() = Color(p.primaryContainer)

    // the kiosk's three neutral steps above the page: card, control on it, control on that
    private val steps get() = listOf(Color(p.panel), Color(p.surface), Color(p.surfaceStrong))

    /** The fill for something lying [level] steps above the page (0 = card on the page). */
    fun step(level: Int): Color = steps[level.coerceIn(0, 2)]

    /** Small round things (badges, status chips); buttons and chips use [Chip]. */
    val Pill = RoundedCornerShape(percent = 50)
    val Chip = RoundedCornerShape(12.dp)
    val Control = RoundedCornerShape(16.dp)
    val Card = RoundedCornerShape(20.dp)
    val PanelShape = RoundedCornerShape(24.dp)

    /** Manrope for everything, like the kiosk: 500 is the running text, 600 titles and figures. */
    val Display = FontFamily(
        Font(R.font.manrope_medium, FontWeight.Normal),
        Font(R.font.manrope_medium, FontWeight.Medium),
        Font(R.font.manrope_semibold, FontWeight.SemiBold),
        Font(R.font.manrope_bold, FontWeight.Bold),
    )
    val Body = Display

    /** Code and logs only. */
    val Mono = FontFamily(Font(R.font.jetbrains_mono_medium, FontWeight.Medium))

    /** The small quiet label (section heads, times, status lines). */
    val Label = TextStyle(fontFamily = Body, fontWeight = FontWeight.SemiBold, fontSize = 13.sp, lineHeight = 18.sp)
}

/** How many steps above the page we are: 0 on the page, 1 inside a card, sheet, dialog or panel. Decides fills, since nothing has an outline. */
val LocalStep = compositionLocalOf { 0 }

private fun scheme(p: Palette): ColorScheme {
    fun c(v: Long) = Color(v)
    return if (p.dark) darkColorScheme(
        primary = c(p.accent),
        onPrimary = c(p.onAccent),
        primaryContainer = c(p.primaryContainer),
        onPrimaryContainer = c(p.onPrimaryContainer),
        secondary = c(p.accent),
        onSecondary = c(p.onAccent),
        secondaryContainer = c(p.secondaryContainer),
        onSecondaryContainer = c(p.onSecondaryContainer),
        tertiary = c(p.warn),
        background = c(p.bgBottom),
        onBackground = c(p.text),
        surface = c(p.panel),
        onSurface = c(p.text),
        surfaceVariant = c(p.surfaceVariant),
        onSurfaceVariant = c(p.textMuted),
        surfaceContainerLowest = c(p.surfaceLowest),
        surfaceContainerLow = c(p.surfaceLow),
        surfaceContainer = c(p.panel),
        surfaceContainerHigh = c(p.surfaceHigh),
        surfaceContainerHighest = c(p.surfaceHighest),
        outline = c(p.textMuted),
        outlineVariant = c(p.borderSoft),
        error = c(p.error),
        onError = c(p.onError),
        errorContainer = c(p.errorContainer),
        onErrorContainer = c(p.onErrorContainer),
    ) else lightColorScheme(
        primary = c(p.accent),
        onPrimary = c(p.onAccent),
        primaryContainer = c(p.primaryContainer),
        onPrimaryContainer = c(p.onPrimaryContainer),
        secondary = c(p.accent),
        onSecondary = c(p.onAccent),
        secondaryContainer = c(p.secondaryContainer),
        onSecondaryContainer = c(p.onSecondaryContainer),
        tertiary = c(p.warn),
        background = c(p.bgBottom),
        onBackground = c(p.text),
        surface = c(p.panel),
        onSurface = c(p.text),
        surfaceVariant = c(p.surfaceVariant),
        onSurfaceVariant = c(p.textMuted),
        surfaceContainerLowest = c(p.surfaceLowest),
        surfaceContainerLow = c(p.surfaceLow),
        surfaceContainer = c(p.panel),
        surfaceContainerHigh = c(p.surfaceHigh),
        surfaceContainerHighest = c(p.surfaceHighest),
        outline = c(p.textMuted),
        outlineVariant = c(p.borderSoft),
        error = c(p.error),
        onError = c(p.onError),
        errorContainer = c(p.errorContainer),
        onErrorContainer = c(p.onErrorContainer),
    )
}

private fun typography(): Typography {
    val base = Typography()
    fun TextStyle.body() = copy(fontFamily = Jarvis.Body, fontWeight = FontWeight.Medium, letterSpacing = 0.sp)
    fun TextStyle.label() = body().copy(fontWeight = FontWeight.SemiBold)
    fun TextStyle.display() = copy(fontFamily = Jarvis.Display, fontWeight = FontWeight.SemiBold, letterSpacing = (-0.02).em)
    fun TextStyle.title() = copy(fontFamily = Jarvis.Display, fontWeight = FontWeight.SemiBold, letterSpacing = 0.sp)
    return base.copy(
        displayLarge = base.displayLarge.display(),
        displayMedium = base.displayMedium.display(),
        displaySmall = base.displaySmall.display(),
        headlineLarge = base.headlineLarge.display(),
        headlineMedium = base.headlineMedium.display(),
        headlineSmall = base.headlineSmall.display(),
        titleLarge = base.titleLarge.display(),
        titleMedium = base.titleMedium.title(),
        titleSmall = base.titleSmall.title(),
        bodyLarge = base.bodyLarge.body(),
        bodyMedium = base.bodyMedium.body(),
        bodySmall = base.bodySmall.body(),
        labelLarge = base.labelLarge.label(),
        labelMedium = base.labelMedium.label(),
        labelSmall = base.labelSmall.label(),
    )
}

/** True when the system asks for no animations (Settings → Accessibility → Remove animations). */
val LocalReducedMotion = staticCompositionLocalOf { false }

@Composable
fun CompanionTheme(content: @Composable () -> Unit) {
    val ctx = LocalContext.current
    remember { Appearance.init(ctx) }
    val sys = isSystemInDarkTheme()
    SideEffect { Appearance.systemDark = sys }
    LifecycleResumeEffect(Unit) {
        Appearance.tick()
        onPauseOrDispose { }
    }
    val pal = Appearance.palette
    val view = LocalView.current
    SideEffect {
        (view.context as? android.app.Activity)?.window?.let {
            androidx.core.view.WindowCompat.getInsetsController(it, view).apply {
                isAppearanceLightStatusBars = !pal.dark
                isAppearanceLightNavigationBars = !pal.dark
            }
        }
    }
    val reduced = remember {
        Settings.Global.getFloat(ctx.contentResolver, Settings.Global.ANIMATOR_DURATION_SCALE, 1f) == 0f
    }
    val type = remember { typography() }
    MaterialTheme(
        colorScheme = scheme(pal),
        typography = type,
        shapes = Shapes(
            extraSmall = RoundedCornerShape(8.dp),
            small = RoundedCornerShape(12.dp),
            medium = RoundedCornerShape(16.dp),
            large = RoundedCornerShape(20.dp),
            extraLarge = RoundedCornerShape(24.dp),
        ),
    ) {
        CompositionLocalProvider(LocalReducedMotion provides reduced, content = content)
    }
}

/** Animation length honoring reduced motion. */
@Composable
fun motionMs(ms: Int): Int = if (LocalReducedMotion.current) 0 else ms

/** The app background: one quiet colour (no glow outside the orb). */
fun Modifier.jarvisBackground(): Modifier = background(Jarvis.BgBottom)

/** A failed card (red) and the current one or news (blue) take a breath of that colour. Amber stays in words and icons: as a fill it turns brown. */
private fun toned(fill: Color, tone: Color): Color =
    if (!tone.isSpecified || tone.copy(alpha = 1f) !in listOf(Jarvis.Error, Jarvis.Accent)) fill else tone.copy(alpha = .1f).compositeOver(fill)

/** A rounded surface without an outline, one step above what it lies on; [tone] says what it means ([toned]). */
@Composable
fun Modifier.glass(shape: Shape = Jarvis.Card, tone: Color = Color.Unspecified, fill: Color = Color.Unspecified): Modifier =
    clip(shape).background(if (fill.isSpecified) fill else toned(Jarvis.step(LocalStep.current), tone), shape)

/** The one card of the app. */
@OptIn(ExperimentalFoundationApi::class)
@Composable
fun GlassCard(
    modifier: Modifier = Modifier,
    tone: Color = Color.Unspecified,
    padding: Dp = 16.dp,
    onClick: (() -> Unit)? = null,
    onLongClick: (() -> Unit)? = null,
    content: @Composable ColumnScope.() -> Unit,
) {
    val tap = when {
        onLongClick != null -> Modifier.combinedClickable(onClick = onClick ?: {}, onLongClick = onLongClick)
        onClick != null -> Modifier.clickable(onClick = onClick)
        else -> Modifier
    }
    Column(modifier.glass(tone = tone).then(tap).padding(padding)) {
        CompositionLocalProvider(LocalStep provides LocalStep.current + 1) { content() }
    }
}

/**
 * The app's small button and chip. [strong]: the action to take here (blue); [selected]: the current choice (filled with the
 * text colour); [on]: something is switched on (amber).
 */
@Composable
@OptIn(ExperimentalFoundationApi::class)
fun Pill(
    text: String, modifier: Modifier = Modifier, strong: Boolean = false, enabled: Boolean = true, selected: Boolean = false, on: Boolean = false,
    icon: ImageVector? = null, onLongClick: (() -> Unit)? = null, onClick: () -> Unit,
) {
    val fill = when {
        !enabled -> Jarvis.step(LocalStep.current.coerceAtLeast(1)).copy(alpha = .5f)
        on -> Jarvis.On
        selected -> Jarvis.Text
        strong -> Jarvis.AccentDim
        else -> Jarvis.step(LocalStep.current.coerceAtLeast(1))
    }
    val ink = when {
        !enabled -> Jarvis.TextMuted
        on -> Jarvis.OnOn
        selected -> Jarvis.BgBottom
        else -> Jarvis.Text
    }
    Row(
        modifier.heightIn(min = 40.dp).clip(Jarvis.Chip).background(fill, Jarvis.Chip)
            .combinedClickable(enabled = enabled, onLongClick = onLongClick, onClick = onClick)
            .semantics { if (selected || on) this.selected = true }
            .padding(horizontal = 14.dp, vertical = 8.dp),
        horizontalArrangement = Arrangement.spacedBy(8.dp, Alignment.CenterHorizontally),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        if (icon != null) Icon(icon, null, Modifier.size(18.dp), tint = ink)
        // two lines rather than a cut word when a large font meets a narrow place
        Text(text, style = MaterialTheme.typography.labelLarge, color = ink, maxLines = 2, overflow = TextOverflow.Ellipsis)
    }
}

/** The small quiet label above a figure, a list or a section. */
@Composable
fun MonoLabel(text: String, modifier: Modifier = Modifier, color: Color = Jarvis.TextMuted) {
    Text(text, modifier, style = Jarvis.Label, color = color, maxLines = 1, overflow = TextOverflow.Ellipsis)
}

/** Screen title with an optional small label above it. */
@Composable
fun ScreenTitle(title: String, kicker: String? = null, modifier: Modifier = Modifier) {
    val inPanel = io.github.jarvis.companion.ui.front.LocalInPanel.current // the panel of the front page has the title already
    if (inPanel && kicker == null) return
    Column(modifier.padding(horizontal = 16.dp, vertical = if (inPanel) 4.dp else 12.dp)) {
        kicker?.let { MonoLabel(it) }
        if (!inPanel) Text(title, style = MaterialTheme.typography.headlineSmall, color = Jarvis.Text)
    }
}

/** A small glowing dot (tab icon for Jarvis, status lights). */
@Composable
fun GlowDot(modifier: Modifier = Modifier, color: Color = Jarvis.Accent, content: @Composable BoxScope.() -> Unit = {}) {
    Box(modifier.clip(CircleShape).background(Brush.radialGradient(listOf(color, color.copy(alpha = 0.25f)))), content = content)
}

/** Material list row on a transparent background (settings pages sit on the gradient). */
@Composable
fun ClearListItem(
    headlineContent: @Composable () -> Unit,
    modifier: Modifier = Modifier,
    supportingContent: (@Composable () -> Unit)? = null,
    trailingContent: (@Composable () -> Unit)? = null,
) = androidx.compose.material3.ListItem(
    headlineContent = headlineContent,
    modifier = modifier,
    supportingContent = supportingContent,
    trailingContent = trailingContent,
    colors = androidx.compose.material3.ListItemDefaults.colors(containerColor = Color.Transparent),
)
