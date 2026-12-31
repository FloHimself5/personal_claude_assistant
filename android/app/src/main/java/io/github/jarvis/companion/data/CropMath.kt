package io.github.jarvis.companion.data

import kotlin.math.max
import kotlin.math.min

/** A crop rectangle in bitmap pixels (left/top inclusive, right/bottom exclusive). */
data class CropRect(val left: Float, val top: Float, val right: Float, val bottom: Float) {
    val width get() = right - left
    val height get() = bottom - top
}

/** What a touch grabs: a corner, an edge, or the inside (move). */
enum class CropHandle { TL, TR, BL, BR, L, T, R, B, MOVE }

/** Pure maths of the dish-photo crop step (cut the dish picture out of a photographed cookbook page). */
object CropMath {
    /** Image of [w]x[h] shown at [scale] with its top-left at ([ox], [oy]) in the view: view → bitmap pixels. */
    fun viewToBitmap(x: Float, y: Float, scale: Float, ox: Float, oy: Float): Pair<Float, Float> =
        (x - ox) / scale to (y - oy) / scale

    /** Scale that fits a [w]x[h] image into a [vw]x[vh] view. */
    fun fitScale(w: Int, h: Int, vw: Float, vh: Float): Float = if (w <= 0 || h <= 0) 1f else min(vw / w, vh / h)

    /** [w]x[h] made smaller so that the longer side is at most [edge]; never bigger. */
    fun within(w: Int, h: Int, edge: Int): Pair<Int, Int> {
        val long = maxOf(w, h)
        if (long <= edge) return w to h
        return maxOf(1, (w.toLong() * edge / long).toInt()) to maxOf(1, (h.toLong() * edge / long).toInt())
    }

    /** Start rectangle: centred, 80 % of the image (or the largest [aspect] rect inside that). */
    fun initial(w: Int, h: Int, aspect: Float? = null): CropRect {
        val r = CropRect(w * 0.1f, h * 0.1f, w * 0.9f, h * 0.9f)
        return if (aspect == null) r else withAspect(r, aspect, w, h)
    }

    /** Keeps [r] inside the image (shifted, then cut) and at least [minSize] px wide/high. */
    fun clamp(r: CropRect, w: Int, h: Int, minSize: Float = 32f): CropRect {
        val cw = min(max(r.width, min(minSize, w.toFloat())), w.toFloat())
        val ch = min(max(r.height, min(minSize, h.toFloat())), h.toFloat())
        val l = min(max(r.left, 0f), w - cw)
        val t = min(max(r.top, 0f), h - ch)
        return CropRect(l, t, l + cw, t + ch)
    }

    /** The largest rect of [aspect] (width / height) centred on [r]'s centre, no bigger than [r] and inside. */
    fun withAspect(r: CropRect, aspect: Float, w: Int, h: Int): CropRect {
        var cw = r.width
        var ch = cw / aspect
        if (ch > r.height) { ch = r.height; cw = ch * aspect }
        if (cw > w) { cw = w.toFloat(); ch = cw / aspect }
        if (ch > h) { ch = h.toFloat(); cw = ch * aspect }
        val cx = (r.left + r.right) / 2
        val cy = (r.top + r.bottom) / 2
        return clamp(CropRect(cx - cw / 2, cy - ch / 2, cx + cw / 2, cy + ch / 2), w, h, 0f)
    }

    /** Handle under bitmap point ([x], [y]); [slop] is the touch radius in bitmap pixels. Null: outside. */
    fun hit(x: Float, y: Float, r: CropRect, slop: Float): CropHandle? {
        val nl = kotlin.math.abs(x - r.left) <= slop
        val nr = kotlin.math.abs(x - r.right) <= slop
        val nt = kotlin.math.abs(y - r.top) <= slop
        val nb = kotlin.math.abs(y - r.bottom) <= slop
        val inX = x >= r.left - slop && x <= r.right + slop
        val inY = y >= r.top - slop && y <= r.bottom + slop
        return when {
            nl && nt -> CropHandle.TL
            nr && nt -> CropHandle.TR
            nl && nb -> CropHandle.BL
            nr && nb -> CropHandle.BR
            nl && inY -> CropHandle.L
            nr && inY -> CropHandle.R
            nt && inX -> CropHandle.T
            nb && inX -> CropHandle.B
            x > r.left && x < r.right && y > r.top && y < r.bottom -> CropHandle.MOVE
            else -> null
        }
    }

    /** Applies a drag of ([dx], [dy]) bitmap px to [handle]; keeps [aspect] (when set), the image bounds and [minSize]. */
    fun drag(r: CropRect, handle: CropHandle, dx: Float, dy: Float, w: Int, h: Int, aspect: Float?, minSize: Float = 32f): CropRect {
        if (handle == CropHandle.MOVE) {
            val l = min(max(r.left + dx, 0f), w - r.width)
            val t = min(max(r.top + dy, 0f), h - r.height)
            return CropRect(l, t, l + r.width, t + r.height)
        }
        var l = r.left; var t = r.top; var rr = r.right; var b = r.bottom
        when (handle) {
            CropHandle.TL -> { l += dx; t += dy }
            CropHandle.TR -> { rr += dx; t += dy }
            CropHandle.BL -> { l += dx; b += dy }
            CropHandle.BR -> { rr += dx; b += dy }
            CropHandle.L -> l += dx
            CropHandle.R -> rr += dx
            CropHandle.T -> t += dy
            CropHandle.B -> b += dy
            CropHandle.MOVE -> Unit
        }
        // bounds and minimum size, moving only the dragged sides
        l = min(max(l, 0f), rr - minSize); rr = max(min(rr, w.toFloat()), l + minSize)
        t = min(max(t, 0f), b - minSize); b = max(min(b, h.toFloat()), t + minSize)
        if (aspect == null) return CropRect(l, t, rr, b)
        // aspect lock: the dragged width (or height, for top/bottom edges) wins; the opposite side is the anchor
        val byHeight = handle == CropHandle.T || handle == CropHandle.B
        var cw = rr - l
        var ch = b - t
        if (byHeight) cw = ch * aspect else ch = cw / aspect
        val anchorLeft = handle in setOf(CropHandle.TR, CropHandle.BR, CropHandle.R, CropHandle.T, CropHandle.B)
        val anchorTop = handle in setOf(CropHandle.BL, CropHandle.BR, CropHandle.B, CropHandle.L, CropHandle.R)
        val maxW = if (anchorLeft) w - l else rr
        val maxH = if (anchorTop) h - t else b
        if (cw > maxW) { cw = maxW; ch = cw / aspect }
        if (ch > maxH) { ch = maxH; cw = ch * aspect }
        val nl = if (anchorLeft) l else rr - cw
        val nt = if (anchorTop) t else b - ch
        return CropRect(nl, nt, nl + cw, nt + ch)
    }

    /** Integer pixel box for Bitmap.createBitmap, inside a [w]x[h] image and at least 1 px. */
    fun pixels(r: CropRect, w: Int, h: Int): IntArray {
        val l = r.left.toInt().coerceIn(0, w - 1)
        val t = r.top.toInt().coerceIn(0, h - 1)
        val cw = r.width.toInt().coerceIn(1, w - l)
        val ch = r.height.toInt().coerceIn(1, h - t)
        return intArrayOf(l, t, cw, ch)
    }
}
