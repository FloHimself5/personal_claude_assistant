package io.github.jarvis.companion.ui.kit

import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.StrokeJoin
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.graphics.vector.PathParser
import androidx.compose.ui.unit.dp

/**
 * The app's one icon set, drawn like the kiosk's (kiosk/web/index.html): 24 px grid, lines of 1.75 with round ends, never
 * filled. The ones the kiosk has are its own paths. A new icon = one line here; tint it like any icon.
 */
object LineIcons {
    const val STROKE = 1.75f

    private fun icon(name: String, vararg paths: String, mirror: Boolean = false): ImageVector =
        ImageVector.Builder(name, 24.dp, 24.dp, 24f, 24f, autoMirror = mirror).apply {
            paths.forEach {
                addPath(
                    PathParser().parsePathString(it).toNodes(), stroke = SolidColor(Color.Black),
                    strokeLineWidth = STROKE, strokeLineCap = StrokeCap.Round, strokeLineJoin = StrokeJoin.Round,
                )
            }
        }.build()

    /** A rounded rectangle and a circle as path data (SVG has elements for them, vectors do not). */
    private fun rect(x: Double, y: Double, w: Double, h: Double, r: Double) =
        "M${x + r} ${y}h${w - 2 * r}a$r $r 0 0 1 $r ${r}v${h - 2 * r}a$r $r 0 0 1 ${-r} ${r}h${-(w - 2 * r)}a$r $r 0 0 1 ${-r} ${-r}v${-(h - 2 * r)}a$r $r 0 0 1 $r ${-r}z"

    private fun circle(x: Double, y: Double, r: Double) = "M${x - r} ${y}a$r $r 0 1 0 ${2 * r} 0a$r $r 0 1 0 ${-2 * r} 0z"

    // ---- the kiosk's own ----
    val Today by lazy { icon("Today", rect(3.5, 5.0, 17.0, 15.5, 3.0), "M3.5 10h17M8 3v4M16 3v4") }
    val Train by lazy { icon("Train", rect(5.5, 3.5, 13.0, 13.5, 3.0), "M5.5 11h13M9 20.5 10.5 17M15 20.5 13.5 17M9 14h.01M15 14h.01") }
    val Todo by lazy { icon("Todo", rect(4.0, 4.0, 16.0, 16.0, 4.0), "m8.5 12.3 2.5 2.5 4.7-5.3") }
    val Weather by lazy {
        icon("Weather", "M8 4V2.5M3.6 5.8 2.5 4.7M12.4 5.8l1.1-1.1M2.7 10H1.5M4.8 11.4A4 4 0 1 1 11.7 8", "M8.5 20a4 4 0 0 1-.3-8 5.5 5.5 0 0 1 10.4 1.3A3.4 3.4 0 0 1 18.5 20z")
    }
    val Shopping by lazy { icon("Shopping", "M5.5 8h13l1 12.5h-15zM8.8 10.5V7a3.2 3.2 0 0 1 6.4 0v3.5") }
    val Light by lazy { icon("Light", "M9.2 17.5c0-2.3-3-3.6-3-7.3a5.8 5.8 0 0 1 11.6 0c0 3.7-3 5-3 7.3zM9.8 20.8h4.4") }
    val Plug by lazy { icon("Plug", "M8.5 3v5M15.5 3v5M6 8h12v3.5a6 6 0 0 1-12 0zM12 17.5V21") }
    val Timer by lazy { icon("Timer", circle(12.0, 13.5, 7.5), "M12 9.5v4l2.5 1.5M9.5 2.5h5") }
    val Mic by lazy { icon("Mic", rect(9.0, 3.0, 6.0, 11.0, 3.0), "M5.5 11.5a6.5 6.5 0 0 0 13 0M12 18v3") }
    val Keyboard by lazy { icon("Keyboard", rect(2.5, 6.0, 19.0, 12.5, 3.0), "M6.5 10h.01M10.2 10h.01M13.8 10h.01M17.5 10h.01M8 14.5h8") }
    val Sound by lazy { icon("Sound", "M4 9.5v5h3.5l4.5 4v-13l-4.5 4zM15.5 9.3a4 4 0 0 1 0 5.4M18 6.8a7.5 7.5 0 0 1 0 10.4") }
    val Sun by lazy { icon("Sun", circle(12.0, 12.0, 4.0), "M12 2.5v2M12 19.5v2M2.5 12h2M19.5 12h2M5.3 5.3l1.4 1.4M17.3 17.3l1.4 1.4M5.3 18.7l1.4-1.4M17.3 6.7l1.4-1.4") }
    val Settings by lazy { icon("Settings", "M4 7h9M18 7h2M4 17h2M11 17h9", circle(15.5, 7.0, 2.5), circle(8.5, 17.0, 2.5)) }
    val Close by lazy { icon("Close", "m6 6 12 12M18 6 6 18") }

    // ---- moving around ----
    val Apps by lazy { icon("Apps", rect(4.0, 4.0, 6.5, 6.5, 2.0), rect(13.5, 4.0, 6.5, 6.5, 2.0), rect(4.0, 13.5, 6.5, 6.5, 2.0), rect(13.5, 13.5, 6.5, 6.5, 2.0)) }
    val Back by lazy { icon("Back", "M20 12H4.5M11 5.5 4.5 12l6.5 6.5", mirror = true) }
    val Right by lazy { icon("Right", "m9.5 5.5 6.5 6.5-6.5 6.5", mirror = true) }
    val Left by lazy { icon("Left", "M14.5 5.5 8 12l6.5 6.5", mirror = true) }
    val Up by lazy { icon("Up", "m5.5 14.5 6.5-6.5 6.5 6.5") }
    val Down by lazy { icon("Down", "m5.5 9.5 6.5 6.5 6.5-6.5") }
    val More by lazy { icon("More", circle(12.0, 5.5, .6), circle(12.0, 12.0, .6), circle(12.0, 18.5, .6)) }
    val Open by lazy { icon("Open", "M9 5.5H6.500a2 2 0 0 0-2 2v10a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V15M13.500 4.500h6v6M19.500 4.500 11 13", mirror = true) }

    // ---- actions ----
    val Add by lazy { icon("Add", "M12 5v14M5 12h14") }
    val Remove by lazy { icon("Remove", "M5 12h14") }
    val Check by lazy { icon("Check", "m5 12.5 4.700 4.700L19 7.500") }
    val Delete by lazy { icon("Delete", "M4.500 7h15M9.500 7V5.500a1.500 1.500 0 0 1 1.500-1.500h2a1.500 1.500 0 0 1 1.500 1.500V7M6.500 7l.800 11.200a2 2 0 0 0 2 1.800h5.400a2 2 0 0 0 2-1.800L17.500 7M10.300 11v5M13.700 11v5") }
    val Search by lazy { icon("Search", circle(11.0, 11.0, 6.5), "m16 16 4.200 4.200") }
    val Send by lazy { icon("Send", "M20.500 3.500 3.500 10.200l6.700 3.600 3.600 6.700zM20.500 3.500l-10.300 10.300", mirror = true) }
    val Refresh by lazy { icon("Refresh", "M19.500 12a7.500 7.500 0 0 1-13.300 4.700M4.500 12a7.500 7.500 0 0 1 13.300-4.700M18.500 3.500v4h-4M5.500 20.500v-4h4") }
    val Attach by lazy { icon("Attach", "m19.500 11.500-7.700 7.700a4.700 4.700 0 0 1-6.700-6.700l8-8a3.100 3.100 0 0 1 4.500 4.500l-7.900 7.900a1.600 1.600 0 0 1-2.200-2.300l7-7") }
    val Edit by lazy { icon("Edit", "M4.500 19.500l1-4.300L16.200 4.500a1.900 1.900 0 0 1 2.700 0l.600.600a1.900 1.900 0 0 1 0 2.700L8.800 18.500zM14 6.700l3.300 3.300") }
    val Undo by lazy { icon("Undo", "M8.500 5 4.500 9l4 4M4.500 9H14a5 5 0 0 1 0 10H9", mirror = true) }
    val Download by lazy { icon("Download", "M12 4v11M7.500 10.800 12 15.300l4.500-4.500M4.500 19.500h15") }
    val ThumbUp by lazy { icon("ThumbUp", "M4 11h3.500v8.500H4zM7.500 11l3.700-7a2.200 2.200 0 0 1 2.200 2.500L13 9.500h5a2 2 0 0 1 2 2.400l-1.200 6a2 2 0 0 1-2 1.600H7.500") }
    val ThumbDown by lazy { icon("ThumbDown", "M4 13h3.500V4.500H4zM7.500 13l3.700 7a2.200 2.200 0 0 0 2.200-2.500l-.4-3h5a2 2 0 0 0 2-2.400l-1.200-6a2 2 0 0 0-2-1.600H7.500") }
    val Pin by lazy { icon("Pin", "M9 4h6l-.700 6 3.200 3.500h-11L9.700 10zM12 13.500V20") }
    val Eye by lazy { icon("Eye", "M2.500 12S6 5.500 12 5.500 21.500 12 21.500 12 18 18.500 12 18.500 2.500 12 2.500 12z", circle(12.0, 12.0, 2.8)) }
    val EyeOff by lazy { icon("EyeOff", "M6.300 7.200A16 16 0 0 0 2.500 12S6 18.500 12 18.500a9.300 9.300 0 0 0 4.200-1M10 5.700a9.800 9.800 0 0 1 2-.200c6 0 9.500 6.500 9.500 6.500a16 16 0 0 1-2.300 3M4 4l16 16") }
    val Play by lazy { icon("Play", "M8 5.500v13l10.500-6.500z") }
    val Pause by lazy { icon("Pause", "M9 5.500v13M15 5.500v13") }

    // ---- signs ----
    val Bell by lazy { icon("Bell", "M6.500 16.500V11a5.500 5.500 0 0 1 11 0v5.500l1.500 1.500H5zM10.300 20.800h3.400M12 5.500V3.500") }
    val Warning by lazy { icon("Warning", "M12 4.500 3.500 19.500h17zM12 10v4.500M12 17h.01") }
    val Info by lazy { icon("Info", circle(12.0, 12.0, 8.5), "M12 11.300v4.700M12 8h.01") }
    val Done by lazy { icon("Done", circle(12.0, 12.0, 8.5), "m8.300 12.300 2.500 2.500 4.900-5.300") }
    val Failed by lazy { icon("Failed", circle(12.0, 12.0, 8.5), "m9.300 9.300 5.400 5.400M14.700 9.300l-5.400 5.400") }
    val Star by lazy { icon("Star", "m12 3.800 2.500 5.300 5.800.800-4.200 4 1 5.800-5.100-2.800-5.100 2.800 1-5.800-4.200-4 5.800-.800z") }
    val Heart by lazy { icon("Heart", "M12 20S4 15.300 4 9.500A4.300 4.300 0 0 1 12 7.300a4.300 4.300 0 0 1 8 2.200C20 15.300 12 20 12 20z") }
    val Lock by lazy { icon("Lock", rect(5.0, 10.5, 14.0, 9.5, 3.0), "M8 10.500V8a4 4 0 0 1 8 0v2.500M12 14.500v1.800") }
    val Snow by lazy { icon("Snow", "M12 3.500v17M4.600 7.700l14.800 8.600M19.400 7.700 4.600 16.300M9.800 4.500 12 6.700l2.200-2.200M9.800 19.500l2.200-2.200 2.200 2.200") }
    val Flame by lazy { icon("Flame", "M12 20.500a6 6 0 0 1-6-6c0-3.200 2-4.700 3-6.500.700-1.300.800-2.700.500-4.500 3.500 1.200 5 4 5 6.500.800-.500 1.200-1.200 1.400-2 1.400 1.700 2.100 4 2.100 6.500a6 6 0 0 1-6 6z") }

    // ---- places in the app ----
    val Home by lazy { icon("Home", "M4 11 12 4l8 7M6 9.500V18a2 2 0 0 0 2 2h8a2 2 0 0 0 2-2V9.500M10 20v-5.500h4V20") }
    val Wallet by lazy { icon("Wallet", "M17.500 8V6a2 2 0 0 0-2-2h-9a2.500 2.500 0 0 0 0 5H18a2 2 0 0 1 2 2v7a2 2 0 0 1-2 2H6.500A2.500 2.500 0 0 1 4 17.500v-11M16 14.500h.01") }
    val Coins by lazy { icon("Coins", circle(9.0, 9.0, 5.0), "M14.700 9.300a5 5 0 1 1-5.400 5.400M9 7.200v3.600") }
    val Mail by lazy { icon("Mail", rect(3.0, 5.5, 18.0, 13.5, 3.0), "m4 7.500 8 6 8-6") }
    val Inbox by lazy { icon("Inbox", "M4 13.500 6.300 6a2 2 0 0 1 1.900-1.500h7.600A2 2 0 0 1 17.700 6L20 13.500V17a2.500 2.500 0 0 1-2.500 2.500h-11A2.500 2.500 0 0 1 4 17zM4 13.500h4.500l1.200 2.200h4.600l1.200-2.200H20") }
    val Pot by lazy { icon("Pot", "M5 10h14v6.500a3 3 0 0 1-3 3H8a3 3 0 0 1-3-3zM2.800 12H5M19 12h2.200M9 4c-1 1 1 1.800 0 3M13.500 4c-1 1 1 1.800 0 3") }
    val Learn by lazy { icon("Learn", "M12 5 2.500 9.500 12 14l9.500-4.500zM6.500 11.500V16c1.500 1.500 3.300 2.200 5.500 2.200s4-.700 5.500-2.200v-4.500M21.500 9.500V15") }
    val Note by lazy { icon("Note", "M7 4h10a2.500 2.500 0 0 1 2.500 2.500v8L14.500 20H7a2.500 2.500 0 0 1-2.500-2.500v-11A2.500 2.500 0 0 1 7 4zM8.500 9h7M8.500 12.700h4M14.500 20v-3a2.500 2.500 0 0 1 2.500-2.500h2.500") }
    val Doc by lazy { icon("Doc", "M7.500 3.500h6L18.500 8.500v9.500a2.500 2.500 0 0 1-2.500 2.500H7.500A2.500 2.500 0 0 1 5 18V6a2.500 2.500 0 0 1 2.500-2.500zM13.500 3.500v5h5M8.700 13h6.300M8.700 16.500h4") }
    val Scan by lazy { icon("Scan", "M4 8V6.500A2.500 2.500 0 0 1 6.500 4H8M16 4h1.500A2.500 2.500 0 0 1 20 6.500V8M20 16v1.500a2.500 2.500 0 0 1-2.500 2.500H16M8 20H6.500A2.500 2.500 0 0 1 4 17.500V16M8 9.500h8M8 12.500h8M8 15.500h5") }
    val Barcode by lazy { icon("Barcode", "M4 8V6.500A2.500 2.500 0 0 1 6.500 4H8M16 4h1.500A2.500 2.500 0 0 1 20 6.500V8M20 16v1.500a2.500 2.500 0 0 1-2.500 2.500H16M8 20H6.500A2.500 2.500 0 0 1 4 17.500V16M8.500 9v6M12 9v6M15.500 9v6") }
    val Contract by lazy { icon("Contract", "M7.500 3.500h9A2.500 2.500 0 0 1 19 6v12a2.500 2.500 0 0 1-2.500 2.500h-9A2.500 2.500 0 0 1 5 18V6a2.500 2.500 0 0 1 2.500-2.500zM8.700 8h6.600M8.700 11.500h6.600M8.700 16.700c1-1.600 1.800-1.600 2.200 0 .5 1 1.300-.700 2-.700.6 0 .7.700 2.400.700") }
    val Receipt by lazy { icon("Receipt", "M6 3.800 8 5l2-1.200L12 5l2-1.200L16 5l2-1.200v16.400L16 19l-2 1.200L12 19l-2 1.200L8 19l-2 1.200zM9 9.500h6M9 13.500h4") }
    val Lists by lazy { icon("Lists", "m4 6.500 1.500 1.500L8 5M4 15.500 5.500 17 8 14M12 6.500h8M12 15.500h8M12 11h5M12 20h5") }
    val Folder by lazy { icon("Folder", "M3.500 7A2.500 2.500 0 0 1 6 4.500h3.300l2.200 2.500H18a2.500 2.500 0 0 1 2.500 2.500V17a2.500 2.500 0 0 1-2.500 2.500H6A2.500 2.500 0 0 1 3.500 17z") }
    val Papers by lazy { icon("Papers", "M4 13h16v4.500a2.500 2.500 0 0 1-2.500 2.500h-11A2.500 2.500 0 0 1 4 17.500zM6 10h12M7.500 7h9M9.500 4h5M10 16.500h4") }
    val Pulse by lazy { icon("Pulse", "M3 12.500h4l2.300-6 4.200 12 2.500-6h5") }
    val Dumbbell by lazy { icon("Dumbbell", rect(4.5, 7.0, 3.5, 10.0, 1.2), rect(16.0, 7.0, 3.5, 10.0, 1.2), "M8 12h8M2.500 10.200v3.600M21.500 10.200v3.600") }
    val Location by lazy { icon("Location", "M12 20.800S5.500 15.200 5.500 10a6.500 6.500 0 0 1 13 0c0 5.200-6.500 10.800-6.500 10.800z", circle(12.0, 10.0, 2.4)) }
    val Car by lazy { icon("Car", "M4 16.500v-4l1.700-5a2.200 2.200 0 0 1 2.100-1.500h8.400a2.200 2.200 0 0 1 2.100 1.500l1.700 5v4a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1zM4.300 12h15.400M7.500 14.800h.01M16.500 14.800h.01M6 17.500V19M18 17.500V19") }
    val Wheel by lazy { icon("Wheel", circle(12.0, 12.0, 8.5), circle(12.0, 12.0, 2.2), "M3.700 10.800l6.100.700M20.300 10.800l-6.100.700M12 14.200v6.300") }
    val Chart by lazy { icon("Chart", "M4.500 4v13a2.500 2.500 0 0 0 2.500 2.500h13M9 15.500v-4M13 15.500V7.500M17 15.500v-5.500") }
    val Server by lazy { icon("Server", rect(4.0, 4.5, 16.0, 6.5, 2.0), rect(4.0, 13.0, 16.0, 6.5, 2.0), "M7.500 7.700h.01M7.500 16.200h.01M11 7.700h5.500M11 16.200h5.500") }
    val Chat by lazy { icon("Chat", "M7 5h10a3 3 0 0 1 3 3v6a3 3 0 0 1-3 3h-5l-4.500 3.500V17H7a3 3 0 0 1-3-3V8a3 3 0 0 1 3-3zM8.500 9.500h7M8.500 12.700h4.500") }
    val Camera by lazy { icon("Camera", "M4 9.500A2.500 2.500 0 0 1 6.500 7h1.300l1.500-2.500h5.400L16.200 7h1.300A2.500 2.500 0 0 1 20 9.500V17a2.500 2.500 0 0 1-2.500 2.500h-11A2.500 2.500 0 0 1 4 17z", circle(12.0, 13.0, 3.3)) }
    val Jar by lazy { icon("Jar", "M8 4h8v3H8zM8 7c-1.500 1-2.500 2-2.500 4v6.500A2.500 2.500 0 0 0 8 20h8a2.500 2.500 0 0 0 2.500-2.500V11c0-2-1-3-2.500-4M5.500 12.500h13M5.500 16.500h13") }
    val Pan by lazy { icon("Pan", circle(9.5, 13.0, 6.0), "m13.900 8.900 6.100-5M7.500 14.500a2.700 2.700 0 0 0 2.500 1.500") }
    val Moon by lazy { icon("Moon", "M19.800 14.300A8 8 0 0 1 9.700 4.200a8 8 0 1 0 10.100 10.100z") }
    val Agents by lazy { icon("Agents", rect(5.0, 8.0, 14.0, 11.0, 3.0), "M12 8V4.500M9.500 12.500v1.300M14.500 12.500v1.300M2.800 12.500v3M21.200 12.500v3", circle(12.0, 3.8, .6)) }
    val Signal by lazy { icon("Signal", "M4.500 18.500v-2M9.500 18.500v-5M14.500 18.500v-8.500M19.500 18.500v-13") }
    val Person by lazy { icon("Person", circle(12.0, 8.0, 4.0), "M4.800 20c.8-3.700 3.500-5.500 7.200-5.500s6.400 1.800 7.200 5.500") }
    val Disk by lazy { icon("Disk", "M4 6.500C4 5 7.600 4 12 4s8 1 8 2.500S16.400 9 12 9 4 8 4 6.500zM4 6.500v11C4 19 7.600 20 12 20s8-1 8-2.500v-11M4 12c0 1.500 3.600 2.500 8 2.500s8-1 8-2.500") }
    val Image by lazy { icon("Image", rect(3.5, 5.0, 17.0, 14.0, 3.0), circle(8.5, 9.7, 1.5), "m4.500 17 5-4.500 3.500 3 2.500-2 4.500 4") }
    val Music by lazy { icon("Music", "M9 17.500V6l10-2v11.500", circle(6.7, 17.5, 2.3), circle(16.7, 15.5, 2.3)) }
    val Video by lazy { icon("Video", rect(3.0, 6.5, 12.5, 11.0, 3.0), "m15.500 11 5.500-3.200v8.400L15.500 13") }
    val Box by lazy { icon("Box", "M12 3.500 4 7.700v8.600l8 4.200 8-4.200V7.700zM4 7.700l8 4.300 8-4.300M12 12v8.500") }
    val Leaf by lazy { icon("Leaf", "M12 20.500V12M12 13.500C12 9.500 9 7 4.500 7c0 4.500 3 6.500 7.500 6.500zM12 11c0-4 3-6.500 7.500-6.500 0 4.500-3 6.500-7.500 6.500z") }
    val Trophy by lazy { icon("Trophy", "M7.500 4h9v5.500a4.500 4.500 0 0 1-9 0zM7.500 5.500h-3c0 3 1 4.700 3.200 5M16.500 5.500h3c0 3-1 4.700-3.200 5M12 14v3.500M8.500 20h7") }

    val Fork by lazy { icon("Fork", "M8 3.500v17M5 3.500v4a3 3 0 0 0 6 0v-4M16.500 20.500v-17c-2 1-3 3.500-3 6.500v3h3") }
    val Plane by lazy { icon("Plane", "M20.500 3.500 3.500 10l5 3.500zM20.500 3.500 14 20.500l-3.500-5zM8.500 13.500v5l2-3") }
    val Gift by lazy { icon("Gift", rect(4.0, 8.5, 16.0, 4.0, 1.2), "M5.500 12.500v5.500a2 2 0 0 0 2 2h9a2 2 0 0 0 2-2v-5.500M12 8.500V20M12 8.500c-3 0-5-1-5-2.800S9.500 3.300 12 8.500zM12 8.500c3 0 5-1 5-2.800S14.500 3.300 12 8.500z") }
    val Glass by lazy { icon("Glass", "M4.500 5h15L12 13zM12 13v7M8.500 20h7") }
    val Swap by lazy { icon("Swap", "M4.500 9h15M15.500 5l4 4-4 4M19.500 15.500h-15M8.500 11.500l-4 4 4 4") }

    /** The icon for an expense category (the server's keys). */
    fun category(key: String): ImageVector = when (key.lowercase()) {
        "groceries", "shopping" -> Shopping
        "restaurant" -> Fork
        "home" -> Home
        "transport" -> Train
        "trip" -> Plane
        "gifts" -> Gift
        "health" -> Pulse
        "fun" -> Video
        "going_out" -> Glass
        "income" -> Coins
        "settle", "transfer" -> Swap
        else -> Receipt
    }

    /** The icon for a file by its type; [locked]: in the vault. */
    fun file(mime: String, locked: Boolean = false, receipt: Boolean = false): ImageVector = when {
        locked -> Lock
        mime.startsWith("image/") -> Image
        mime == "application/pdf" -> Doc
        receipt -> Receipt
        mime.startsWith("text/") || mime == "application/json" -> Note
        mime.startsWith("audio/") -> Music
        mime.startsWith("video/") -> Video
        else -> Folder
    }
}
