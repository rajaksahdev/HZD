package org.hazardlens.core

import java.time.OffsetDateTime
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.boolean
import kotlinx.serialization.json.int
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import org.junit.jupiter.api.Assertions.assertEquals
import org.junit.jupiter.api.Assertions.assertTrue
import org.junit.jupiter.api.Test

/**
 * The Kotlin core must sign-check, accept and refuse exactly what Python does. vectors.json is
 * written by `python -m scripts.android_vectors` from the Python code itself.
 */
class VectorsTest {
    private val v: JsonObject = Json.parseToJsonElement(
        javaClass.getResource("/vectors.json")!!.readText(Charsets.UTF_8),
    ).jsonObject

    private fun trusted(o: JsonObject) = o.mapValues { it.value.jsonPrimitive.content }

    @Test
    fun canonicalBytesMatchPython() {
        for (case in v.getValue("canonical").jsonArray) {
            val c = case.jsonObject
            val parsed = Json.parseToJsonElement(c.getValue("json").jsonPrimitive.content)
            assertEquals(c.getValue("canonical").jsonPrimitive.content, Canonical.write(parsed))
        }
    }

    @Test
    fun pythonFloatRepr() {
        val cases = mapOf(
            1.0 to "1.0", 0.1 to "0.1", 1e-5 to "1e-05", 0.0001 to "0.0001", 1e16 to "1e+16",
            1234567890123456.0 to "1234567890123456.0", -0.0 to "-0.0", 0.1 + 0.2 to "0.30000000000000004",
            72.80123 to "72.80123", 2.5e-7 to "2.5e-07", 1.5e300 to "1.5e+300", 123.0 to "123.0",
            -19.5 to "-19.5", 5e-324 to "5e-324",
        )
        for ((d, s) in cases) assertEquals(s, Canonical.pyFloat(d), "repr of $d")
    }

    @Test
    fun routePackVerdictsMatchPython() {
        val keys = trusted(v.getValue("pack_trusted").jsonObject)
        for (case in v.getValue("packs").jsonArray) {
            val c = case.jsonObject
            val got = RoutePack.check(
                c.getValue("pack"), keys, OffsetDateTime.parse(c.getValue("now").jsonPrimitive.content),
                c.getValue("last_sequence").jsonPrimitive.int,
            )
            val want = Verdict(c.getValue("ok").jsonPrimitive.boolean, c.getValue("reason").jsonPrimitive.content)
            assertEquals(want, got, c.getValue("name").jsonPrimitive.content)
        }
    }

    @Test
    fun alertVerdictsMatchPythonInOrder() {
        val a = v.getValue("alerts").jsonObject
        val keys = trusted(a.getValue("trusted").jsonObject)
        val now = OffsetDateTime.parse(a.getValue("now").jsonPrimitive.content)
        val phone = AlertPhone()
        for (case in a.getValue("sequence").jsonArray) {
            val c = case.jsonObject
            val want = Verdict(c.getValue("ok").jsonPrimitive.boolean, c.getValue("reason").jsonPrimitive.content)
            val got = phone.check(c.getValue("body"), keys, now)
            assertEquals(want, got, c.getValue("name").jsonPrimitive.content)
            val action = c["action"]?.let { if (it is kotlinx.serialization.json.JsonNull) null else it.jsonPrimitive.content }
            assertEquals(action, if (got.ok) AlarmRule.action(c.getValue("body").jsonObject) else null,
                c.getValue("name").jsonPrimitive.content)
        }
    }

    @Test
    fun linesRebuiltFromFragmentsMatchPython() {
        val pack = v.getValue("packs").jsonArray[0].jsonObject.getValue("pack").jsonObject
        val cases = v.getValue("unroll").jsonArray
        assertTrue(cases.size > 0)
        for (case in cases) {
            val c = case.jsonObject
            val route = RoutePack.routes(pack, c.getValue("cell").jsonPrimitive.content, c.getValue("profile").jsonPrimitive.content)
                .first { it.kind == c.getValue("kind").jsonPrimitive.content }
            val want = c.getValue("line").jsonArray.map {
                Pair(it.jsonArray[0].jsonPrimitive.content.toDouble(), it.jsonArray[1].jsonPrimitive.content.toDouble())
            }
            assertEquals(want, RoutePack.unroll(pack, route.line))
        }
    }

    @Test
    fun polylineDecodesGooglesExample() {
        assertEquals(
            listOf(Pair(38.5, -120.2), Pair(40.7, -120.95), Pair(43.252, -126.453)),
            Polyline.decode("_p~iF~ps|U_ulLnnqC_mqNvxq`@"),
        )
    }
}
