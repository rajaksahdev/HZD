package org.hazardlens.core

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.long
import org.junit.jupiter.api.Assertions.assertEquals
import org.junit.jupiter.api.Assertions.assertNotEquals
import org.junit.jupiter.api.Test
import org.junit.jupiter.api.assertThrows

/** Stage 40: the gateway phone signs requests byte for byte as Python's delivery/gateway.py. */
class GatewayTest {
    private val v = Json.parseToJsonElement(
        javaClass.getResource("/vectors.json")!!.readText(Charsets.UTF_8),
    ).jsonObject.getValue("gateway").jsonObject

    @Test
    fun signaturesMatchPython() {
        val key = Gateway.keyFromHex(v.getValue("key").jsonPrimitive.content)
        assertEquals(v.getValue("window").jsonPrimitive.long, Gateway.WINDOW_SECONDS)
        for (case in v.getValue("cases").jsonArray) {
            val c = case.jsonObject
            fun s(k: String) = c.getValue(k).jsonPrimitive.content
            val body = s("body").toByteArray(Charsets.UTF_8)
            val time = c.getValue("time").jsonPrimitive.long
            assertEquals(s("string"), Gateway.stringToSign(s("method"), s("path"), time, body))
            assertEquals(s("sign"), Gateway.sign(key, s("method"), s("path"), time, body))
        }
    }

    @Test
    fun anyChangeChangesTheSignature() {
        val key = Gateway.keyFromHex("00".repeat(32))
        val base = Gateway.sign(key, "POST", "/gateway/sent", 1L, "{}".toByteArray())
        assertNotEquals(base, Gateway.sign(key, "POST", "/gateway/sent", 2L, "{}".toByteArray()))
        assertNotEquals(base, Gateway.sign(key, "POST", "/gateway/inbound", 1L, "{}".toByteArray()))
        assertNotEquals(base, Gateway.sign(key, "POST", "/gateway/sent", 1L, "{ }".toByteArray()))
        assertThrows<IllegalArgumentException> { Gateway.keyFromHex("abc") }
    }
}
