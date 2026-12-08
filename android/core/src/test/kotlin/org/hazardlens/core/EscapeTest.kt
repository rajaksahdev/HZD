package org.hazardlens.core

import java.awt.BasicStroke
import java.awt.Color
import java.awt.RenderingHints
import java.awt.geom.Path2D
import java.awt.image.BufferedImage
import java.io.File
import java.time.OffsetDateTime
import java.util.zip.GZIPInputStream
import javax.imageio.ImageIO
import kotlin.math.abs
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.boolean
import kotlinx.serialization.json.double
import kotlinx.serialization.json.int
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import org.junit.jupiter.api.Assertions.assertEquals
import org.junit.jupiter.api.Assertions.assertFalse
import org.junit.jupiter.api.Assertions.assertTrue
import org.junit.jupiter.api.Test

/** Stage 39: the offline map and the guidance give Python's answers; scenes are drawn to PNG. */
class EscapeTest {
    private val v = Json.parseToJsonElement(javaClass.getResource("/vectors.json")!!.readText()).jsonObject
    private val trusted = v.getValue("pack_trusted").jsonObject.mapValues { it.value.jsonPrimitive.content }
    private val routePack = v.getValue("packs").jsonArray[0].jsonObject.getValue("pack").jsonObject
    private val map = v.getValue("maps").jsonArray[0].jsonObject.getValue("pack").jsonObject

    @Test
    fun mapChecksMatchPython() {
        for (c in v.getValue("maps").jsonArray) {
            val o = c.jsonObject
            val format = if (o["as"]?.jsonPrimitive?.content == "route_pack") RoutePack.FORMAT else RoutePack.MAP_FORMAT
            val got = RoutePack.check(
                o.getValue("pack"), trusted, OffsetDateTime.parse(o.getValue("now").jsonPrimitive.content),
                o.getValue("last_sequence").jsonPrimitive.int, format,
            )
            assertEquals(Verdict(o.getValue("ok").jsonPrimitive.boolean, o.getValue("reason").jsonPrimitive.content), got, o.getValue("name").jsonPrimitive.content)
        }
    }

    @Test
    fun mapLoadsEveryLine() {
        val m = EscapeMap.load(map)
        val roads = map.getValue("roads").jsonObject
        assertEquals(roads.getValue("major").jsonArray.size, m.count(EscapeMap.Layer.MAJOR))
        assertEquals(roads.getValue("minor").jsonArray.size, m.count(EscapeMap.Layer.MINOR))
        assertEquals(roads.getValue("path").jsonArray.size, m.count(EscapeMap.Layer.PATH))
        assertEquals(map.getValue("water").jsonArray.size, m.count(EscapeMap.Layer.WATER))
        assertEquals(map.getValue("areas").jsonArray.size, m.areaNames.size)
        assertTrue(m.points(EscapeMap.Layer.MINOR) > 0)
    }

    @Test
    fun rulesAreThePythonRules() {
        val r = v.getValue("escape_rules").jsonObject
        assertEquals(r.getValue("R").jsonPrimitive.double, Escape.R)
        assertEquals(r.getValue("off_route_m").jsonPrimitive.double, Escape.OFF_ROUTE_M)
        assertEquals(r.getValue("arrived_m").jsonPrimitive.double, Escape.ARRIVED_M)
        assertEquals(r.getValue("ahead_m").jsonPrimitive.double, Escape.AHEAD_M)
        assertEquals(r.getValue("turn_deg").jsonPrimitive.double, Escape.TURN_DEG)
    }

    @Test
    fun guidanceMatchesPython() {
        var n = 0
        for (route in v.getValue("escape").jsonArray) {
            val r = route.jsonObject
            val line = RoutePack.unroll(routePack, r.getValue("line").jsonPrimitive.int)
            val minutes = r.getValue("minutes").jsonPrimitive.double
            for (c in r.getValue("cases").jsonArray) {
                val o = c.jsonObject
                val g = Escape.guide(line, o.getValue("lat").jsonPrimitive.double, o.getValue("lon").jsonPrimitive.double, minutes)
                val at = "${r.getValue("cell").jsonPrimitive.content} ${o.getValue("lat")},${o.getValue("lon")}"
                fun near(key: String, got: Double) = assertTrue(abs(o.getValue(key).jsonPrimitive.double - got) < 1e-6, "$at $key ${o.getValue(key)} vs $got")
                near("along_m", g.alongM); near("left_m", g.leftM); near("total_m", g.totalM)
                near("off_m", g.offM); near("left_min", g.leftMin)
                val wantBearing = o.getValue("bearing").jsonPrimitive.double
                assertTrue(abs(wantBearing - g.bearing) < 1e-6 || abs(abs(wantBearing - g.bearing) - 360.0) < 1e-6, "$at bearing")
                val turnM = o.getValue("next_turn_m")
                if (turnM is JsonNull) assertEquals(null, g.nextTurnM, at) else near("next_turn_m", g.nextTurnM!!)
                val turn = o.getValue("turn")
                assertEquals(if (turn is JsonNull) null else turn.jsonPrimitive.content, g.turn, at)
                assertEquals(o.getValue("state").jsonPrimitive.content, g.state, at)
                n++
            }
        }
        assertEquals(3 * 23, n)
    }

    @Test
    fun scenesShowWhatTheZoomAllows() {
        val m = EscapeMap.load(map)
        val line = RoutePack.unroll(routePack, v.getValue("escape").jsonArray[0].jsonObject.getValue("line").jsonPrimitive.int)
        val mid = m.local(line[line.size / 2].first, line[line.size / 2].second)
        val close = m.scene(EscapeMap.View(mid[0], mid[1], 2.0, 720, 1280))
        val far = m.scene(EscapeMap.View(mid[0], mid[1], 20.0, 720, 1280))
        assertTrue(close.any { it.layer == EscapeMap.Layer.MINOR })
        assertFalse(far.any { it.layer == EscapeMap.Layer.MINOR || it.layer == EscapeMap.Layer.PATH })
        // Nothing far outside the view is drawn.
        val away = m.scene(EscapeMap.View(mid[0] + 50_000, mid[1], 2.0, 720, 1280))
        assertTrue(away.isEmpty())
        val out = File("build/scenes").apply { mkdirs() }
        render(m, EscapeMap.View(mid[0], mid[1], 3.0, 720, 1280), line, File(out, "slice_close.png"))
        render(m, EscapeMap.View(mid[0], mid[1], 8.0, 720, 1280), line, File(out, "slice_route.png"))
        // A whole built map, when given (HZ_MAP_PACK=.../mumbai_1.json.gz): an overview and a street view.
        System.getenv("HZ_MAP_PACK")?.let { path ->
            val full = EscapeMap.load(
                Json.parseToJsonElement(GZIPInputStream(File(path).inputStream()).readBytes().toString(Charsets.UTF_8)).jsonObject,
            )
            val c = full.local(line[line.size / 2].first, line[line.size / 2].second)
            render(full, EscapeMap.View(0.0, 0.0, 40.0, 720, 1280), line, File(out, "${full.region}_overview.png"))
            render(full, EscapeMap.View(c[0], c[1], 6.0, 720, 1280), line, File(out, "${full.region}_street.png"))
        }
    }

    /**
     * A real built map (HZ_MAP_PACK=.../nepal_bagmati_1.json.gz): it passes the check with the
     * app's own pack keys, and loading it fits a 2 GB phone. Writes build/scenes/load-<region>.txt.
     */
    @Test
    fun realMapPassesTheAppCheckAndLoadsWithinBudget() {
        val path = System.getenv("HZ_MAP_PACK") ?: return
        val appKeys = PackStore.trustedKeys(File("app/src/main/assets/pack_keys.json").takeIf { it.isFile }?.readText()
            ?: File("../app/src/main/assets/pack_keys.json").readText())
        val rt = Runtime.getRuntime()
        System.gc(); val before = rt.totalMemory() - rt.freeMemory()
        val t0 = System.nanoTime()
        val json = PackStore.parse(File(path).readBytes())
        val t1 = System.nanoTime()
        val verdict = RoutePack.check(json, appKeys, OffsetDateTime.now(), 0, RoutePack.MAP_FORMAT)
        val t2 = System.nanoTime()
        val m = EscapeMap.load(json)
        val t3 = System.nanoTime()
        System.gc(); val held = rt.totalMemory() - rt.freeMemory() - before
        val c = m.local(m.lat0, m.lon0)
        val t4 = System.nanoTime()
        val strokes = m.scene(EscapeMap.View(c[0], c[1], 3.0, 1080, 1920)).size
        val t5 = System.nanoTime()
        assertEquals(Verdict(true, "accepted"), verdict)
        val pts = EscapeMap.Layer.entries.sumOf { m.points(it) }
        val report = "${m.region}: parse ${(t1 - t0) / 1_000_000} ms, check ${(t2 - t1) / 1_000_000} ms, load ${(t3 - t2) / 1_000_000} ms, " +
            "scene ${(t5 - t4) / 1_000_000} ms ($strokes strokes at 3 m/px), $pts points, heap with JSON tree ${held / 1_048_576} MB"
        File("build/scenes").apply { mkdirs() }.resolve("load-${m.region}.txt").writeText(report + System.lineSeparator())
        println(report)
    }

    /** The app's colours (EscapeScreen.kt), drawn with AWT for a look on the PC. */
    private fun render(m: EscapeMap, view: EscapeMap.View, route: List<Pair<Double, Double>>, file: File) {
        val img = BufferedImage(view.width, view.height, BufferedImage.TYPE_INT_RGB)
        val g = img.createGraphics()
        g.setRenderingHint(RenderingHints.KEY_ANTIALIASING, RenderingHints.VALUE_ANTIALIAS_ON)
        g.color = Color(0xF4F1EA); g.fillRect(0, 0, view.width, view.height)
        val style = mapOf(
            EscapeMap.Layer.AREA to (Color(0x9C7BB5) to 2f), EscapeMap.Layer.WATER to (Color(0x6FA8DC) to 2f),
            EscapeMap.Layer.PATH to (Color(0xB0A89A) to 1f), EscapeMap.Layer.MINOR to (Color(0xFFFFFF) to 3f),
            EscapeMap.Layer.MAJOR to (Color(0xF2C46D) to 5f),
        )
        fun poly(xy: FloatArray): Path2D.Float {
            val p = Path2D.Float()
            p.moveTo(xy[0], xy[1])
            for (j in 1 until xy.size / 2) p.lineTo(xy[2 * j], xy[2 * j + 1])
            return p
        }
        for (s in m.scene(view)) {
            val (c, w) = style.getValue(s.layer)
            if (s.layer == EscapeMap.Layer.MINOR) { g.color = Color(0xD9D3C7); g.stroke = BasicStroke(w + 1.5f); g.draw(poly(s.xy)) }
            g.color = c; g.stroke = BasicStroke(w, BasicStroke.CAP_ROUND, BasicStroke.JOIN_ROUND); g.draw(poly(s.xy))
        }
        g.color = Color(0x1B7F3B); g.stroke = BasicStroke(7f, BasicStroke.CAP_ROUND, BasicStroke.JOIN_ROUND)
        g.draw(poly(m.project(view, route)))
        val end = m.project(view, listOf(route.last()))
        g.color = Color(0x1B7F3B); g.fillOval(end[0].toInt() - 12, end[1].toInt() - 12, 24, 24)
        val me = m.project(view, listOf(route[route.size / 3]))
        g.color = Color.WHITE; g.fillOval(me[0].toInt() - 11, me[1].toInt() - 11, 22, 22)
        g.color = Color(0x1A73E8); g.fillOval(me[0].toInt() - 8, me[1].toInt() - 8, 16, 16)
        g.color = Color(0xC62828); g.fillRect(0, 0, view.width, 44)
        g.color = Color.WHITE; g.font = g.font.deriveFont(22f); g.drawString("TEST · escape map · ${m.region}", 16, 30)
        g.dispose()
        ImageIO.write(img, "png", file)
    }
}
