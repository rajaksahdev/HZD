package org.hazardlens.core

import java.nio.file.Files
import java.time.OffsetDateTime
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.boolean
import kotlinx.serialization.json.double
import org.junit.jupiter.api.Assertions.assertEquals
import org.junit.jupiter.api.Assertions.assertFalse
import org.junit.jupiter.api.Assertions.assertTrue
import org.junit.jupiter.api.Test

/** Stage 38: the phone's own cell and its filter give exactly Python's answers. */
class AreasTest {
    private val v = Json.parseToJsonElement(javaClass.getResource("/vectors.json")!!.readText()).jsonObject

    @Test
    fun cellsMatchPythonH3() {
        val cases = v.getValue("cells").jsonArray
        assertEquals(60, cases.size)
        for (c in cases) {
            val o = c.jsonObject
            val want = o.getValue("cell").jsonPrimitive.content
            assertEquals(want, Cells.at(o.getValue("lat").jsonPrimitive.double, o.getValue("lon").jsonPrimitive.double), o.toString())
            assertTrue(Cells.valid(want))
        }
        assertFalse(Cells.valid("87608b010ffffff")) // res 7, not a phone's cell
        assertFalse(Cells.valid("not a cell"))
    }

    @Test
    fun packAreasMatchPython() {
        val pack = v.getValue("packs").jsonArray[0].jsonObject.getValue("pack").jsonObject
        val want = v.getValue("areas").jsonObject.getValue("pack_areas").jsonObject
        assertTrue(want.isNotEmpty())
        for ((cell, areas) in want) {
            assertEquals(areas.jsonArray.map { it.jsonPrimitive.content }.toSet(), RoutePack.areasOf(pack, cell), cell)
        }
        assertEquals(emptySet<String>(), RoutePack.areasOf(pack, "88608b0000fffff"))
    }

    @Test
    fun phonesInDifferentPlacesActAsPython() {
        val a = v.getValue("areas").jsonObject
        val trusted = a.getValue("trusted").jsonObject.mapValues { it.value.jsonPrimitive.content }
        val now = OffsetDateTime.parse(a.getValue("now").jsonPrimitive.content)
        for (run in a.getValue("runs").jsonArray) {
            val r = run.jsonObject
            val inbox = AlertInbox(Files.createTempDirectory("area").resolve("inbox.json").toFile(), trusted)
            for (case in r.getValue("cases").jsonArray) {
                val c = case.jsonObject
                val areas = c.getValue("areas").let { if (it is JsonNull) null else it.jsonArray.map { x -> x.jsonPrimitive.content }.toSet() }
                val got = inbox.receive(c.getValue("body"), now, areas)
                val name = r.getValue("name").jsonPrimitive.content
                assertEquals(Verdict(c.getValue("ok").jsonPrimitive.boolean, c.getValue("reason").jsonPrimitive.content), got.verdict, name)
                val action = c.getValue("action").let { if (it is JsonNull) null else it.jsonPrimitive.content }
                assertEquals(action, got.action, name)
            }
        }
    }
}
