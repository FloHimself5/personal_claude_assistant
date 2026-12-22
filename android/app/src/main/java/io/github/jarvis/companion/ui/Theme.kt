package io.github.jarvis.companion.ui

import android.provider.Settings
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.clickable
import androidx.compose.foundation.combinedClickable
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxScope
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.padding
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
import androidx.compose.runtime.staticCompositionLocalOf
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.Offset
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
import androidx.compose.ui.draw.drawBehind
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

    val Pill = RoundedCornerShape(percent = 50)
    val Card = RoundedCornerShape(16.dp)

    val Display = FontFamily(Font(R.font.manrope_semibold, FontWeight.SemiBold), Font(R.font.manrope_extrabold, FontWeight.ExtraBold))
    val Body = FontFamily(
        Font(R.font.inter_regular, FontWeight.Normal),
        Font(R.font.inter_medium, FontWeight.Medium),
        Font(R.font.inter_semibold, FontWeight.SemiBold),
    )
    val Mono = FontFamily(Font(R.font.jetbrains_mono_medium, FontWeight.Medium))

    /** Uppercase mono label (status line, time column, tab labels). */
    val Label = TextStyle(fontFamily = Mono, fontWeight = FontWeight.Medium, fontSize = 11.sp, letterSpacing = 0.12.em)
}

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
        outline = c(p.border),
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
        outline = c(p.border),
        outlineVariant = c(p.borderSoft),
        error = c(p.error),
        onError = c(p.onError),
        errorContainer = c(p.errorContainer),
        onErrorContainer = c(p.onErrorContainer),
    )
}

private fun typography(): Typography {
    val base = Typography()
    fun TextStyle.body() = copy(fontFamily = Jarvis.Body, letterSpacing = 0.1.sp)
    fun TextStyle.display() = copy(fontFamily = Jarvis.Display, fontWeight = FontWeight.ExtraBold)
    return base.copy(
        displayLarge = base.displayLarge.display(),
        displayMedium = base.displayMedium.display(),
        displaySmall = base.displaySmall.display(),
        headlineLarge = base.headlineLarge.display(),
        headlineMedium = base.headlineMedium.display(),
        headlineSmall = base.headlineSmall.display(),
        titleLarge = base.titleLarge.display(),
        titleMedium = base.titleMedium.copy(fontFamily = Jarvis.Display, fontWeight = FontWeight.SemiBold),
        titleSmall = base.titleSmall.copy(fontFamily = Jarvis.Display, fontWeight = FontWeight.SemiBold),
        bodyLarge = base.bodyLarge.body(),
        bodyMedium = base.bodyMedium.body(),
        bodySmall = base.bodySmall.body(),
        labelLarge = base.labelLarge.body(),
        labelMedium = base.labelMedium.body(),
        labelSmall = base.labelSmall.body(),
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
            extraLarge = RoundedCornerShape(28.dp),
        ),
    ) {
        CompositionLocalProvider(LocalReducedMotion provides reduced, content = content)
    }
}

/** Animation length honoring reduced motion. */
@Composable
fun motionMs(ms: Int): Int = if (LocalReducedMotion.current) 0 else ms

/** The app background: radial navy glow fading to near black. */
fun Modifier.jarvisBackground(): Modifier = background(Jarvis.BgBottom).drawBehind {
    drawRect(
        Brush.radialGradient(
            0f to Jarvis.BgTop,
            0.62f to Jarvis.BgBottom,
            center = Offset(size.width / 2f, size.height * 0.28f),
            radius = maxOf(size.width, size.height) * 0.9f,
        ),
    )
}

/** Translucent cyan-tinted surface with a hairline border. */
fun Modifier.glass(shape: Shape = Jarvis.Card, border: Color = Jarvis.BorderSoft, fill: Color = Jarvis.Surface): Modifier =
    clip(shape).background(fill, shape).border(BorderStroke(1.dp, border), shape)

@OptIn(ExperimentalFoundationApi::class)
@Composable
fun GlassCard(
    modifier: Modifier = Modifier,
    border: Color = Jarvis.BorderSoft,
    padding: Dp = 14.dp,
    onClick: (() -> Unit)? = null,
    onLongClick: (() -> Unit)? = null,
    content: @Composable ColumnScope.() -> Unit,
) {
    val tap = when {
        onLongClick != null -> Modifier.combinedClickable(onClick = onClick ?: {}, onLongClick = onLongClick)
        onClick != null -> Modifier.clickable(onClick = onClick)
        else -> Modifier
    }
    Column(
        modifier.glass(border = border).then(tap).padding(padding),
        content = content,
    )
}

/** Rounded pill (chips, small buttons). `strong` = filled with the accent tint. */
@Composable
@OptIn(androidx.compose.foundation.ExperimentalFoundationApi::class)
fun Pill(text: String, modifier: Modifier = Modifier, strong: Boolean = false, enabled: Boolean = true, onLongClick: (() -> Unit)? = null, onClick: () -> Unit) {
    Box(
        modifier
            .clip(Jarvis.Pill)
            .background(if (strong) Jarvis.SurfaceStrong else Color.Transparent, Jarvis.Pill)
            .border(1.dp, if (enabled) Jarvis.Border else Jarvis.BorderSoft, Jarvis.Pill)
            .combinedClickable(enabled = enabled, onLongClick = onLongClick, onClick = onClick)
            .padding(horizontal = 14.dp, vertical = 7.dp),
        contentAlignment = Alignment.Center,
    ) {
        Text(
            text,
            style = MaterialTheme.typography.labelLarge.copy(fontWeight = FontWeight.Medium),
            color = if (enabled) Jarvis.Text else Jarvis.TextMuted,
            maxLines = 1,
        )
    }
}

/** Uppercase mono label. */
@Composable
fun MonoLabel(text: String, modifier: Modifier = Modifier, color: Color = Jarvis.TextMuted) {
    Text(text.uppercase(), modifier, style = Jarvis.Label, color = color, maxLines = 1)
}

/** Screen title in the display face with an optional mono kicker above it. */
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
