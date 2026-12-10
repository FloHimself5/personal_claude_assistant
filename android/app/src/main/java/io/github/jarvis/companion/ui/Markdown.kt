package io.github.jarvis.companion.ui

import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.LinkAnnotation
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.TextLinkStyles
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextDecoration
import androidx.compose.ui.text.withLink
import androidx.compose.ui.text.withStyle

/** A run of text with light markdown styling. */
data class Seg(
    val text: String,
    val bold: Boolean = false,
    val italic: Boolean = false,
    val code: Boolean = false,
    val url: String? = null,
)

private val TOKEN = Regex(
    "```(?:[a-zA-Z0-9]*\\n)?([\\s\\S]*?)```" +        // 1 code block
        "|`([^`\\n]+)`" +                             // 2 inline code
        "|\\*\\*(.+?)\\*\\*" +                        // 3 bold
        "|__(.+?)__" +                                // 4 bold
        "|(?<![\\w*])\\*(?!\\s)(.+?)(?<!\\s)\\*(?!\\w)" + // 5 italic
        "|(?<!\\w)_(?!\\s)(.+?)(?<!\\s)_(?!\\w)" +   // 6 italic
        "|\\[([^\\]\\n]+)]\\((https?://[^)\\s]+)\\)" + // 7,8 link
        "|(https?://[^\\s<>()]+[^\\s<>().,;:!?'\"])",   // 9 bare url
)

/** Splits markdown-light text (bold, italics, code, links) into styled runs. Nesting is not supported. */
fun parseMarkdown(text: String): List<Seg> {
    val out = mutableListOf<Seg>()
    var pos = 0
    for (m in TOKEN.findAll(text)) {
        if (m.range.first > pos) out += Seg(text.substring(pos, m.range.first))
        val g = m.groups
        out += when {
            g[1] != null -> Seg(g[1]!!.value.trimEnd('\n'), code = true)
            g[2] != null -> Seg(g[2]!!.value, code = true)
            g[3] != null -> Seg(g[3]!!.value, bold = true)
            g[4] != null -> Seg(g[4]!!.value, bold = true)
            g[5] != null -> Seg(g[5]!!.value, italic = true)
            g[6] != null -> Seg(g[6]!!.value, italic = true)
            g[7] != null -> Seg(g[7]!!.value, url = g[8]!!.value)
            else -> Seg(g[9]!!.value, url = g[9]!!.value)
        }
        pos = m.range.last + 1
    }
    if (pos < text.length) out += Seg(text.substring(pos))
    return out
}

fun markdownToAnnotated(text: String, linkColor: Color, codeBackground: Color): AnnotatedString =
    buildAnnotatedString {
        for (s in parseMarkdown(text)) {
            val style = SpanStyle(
                fontWeight = if (s.bold) FontWeight.Bold else null,
                fontStyle = if (s.italic) FontStyle.Italic else null,
                fontFamily = if (s.code) FontFamily.Monospace else null,
                background = if (s.code) codeBackground else Color.Unspecified,
            )
            if (s.url != null) {
                val linkStyle = TextLinkStyles(SpanStyle(color = linkColor, textDecoration = TextDecoration.Underline))
                withLink(LinkAnnotation.Url(s.url, linkStyle)) { append(s.text) }
            } else {
                withStyle(style) { append(s.text) }
            }
        }
    }
