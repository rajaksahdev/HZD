package org.hazardlens.core

import java.nio.file.Files
import java.time.OffsetDateTime
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import org.junit.jupiter.api.Assertions.assertEquals
import org.junit.jupiter.api.Assertions.assertTrue
import org.junit.jupiter.api.Test

class AlertInboxTest {
    private val v = Json.parseToJsonElement(javaClass.getResource("/vectors.json")!!.readText()).jsonObject
    private val a = v.getValue("alerts").jsonObject
    private val trusted = a.getValue("trusted").jsonObject.mapValues { it.value.jsonPrimitive.content }
    private val now = OffsetDateTime.parse(a.getValue("now").jsonPrimitive.content)
    private val cases = a.getValue("sequence").jsonArray.associate {
        it.jsonObject.getValue("name").jsonPrimitive.content to it.jsonObject.getValue("body").jsonObject
    }

    // The vector keys are test keys under an hzd- id like real alert keys; the inbox filters by prefix.
    private fun file() = Files.createTempDirectory("inbox").resolve("alerts.json").toFile()

    @Test
    fun ringsNotifiesAndClearsAsPython() {
        val inbox = AlertInbox(file(), trusted)
        assertEquals("notify", inbox.receive(cases.getValue("alarm: orange alert"), now).action)
        assertEquals("ring", inbox.receive(cases.getValue("alarm: red update"), now).action)
        assertEquals(1, inbox.active(now).size)
        assertEquals("notify", inbox.receive(cases.getValue("alarm: downgraded to orange"), now).action)
        assertEquals("clear", inbox.receive(cases.getValue("alarm: cancel"), now).action)
        assertTrue(inbox.active(now).isEmpty())
        assertEquals(Decision(Verdict(false, "old"), null, null), inbox.receive(cases.getValue("alarm: after the cancel"), now))
    }

    @Test
    fun aRestartRemembersWhatWasAccepted() {
        val f = file()
        AlertInbox(f, trusted).receive(cases.getValue("alarm: red update"), now)
        val again = AlertInbox(f, trusted)
        assertEquals(Verdict(false, "repeat"), again.receive(cases.getValue("alarm: red update"), now).verdict)
        assertEquals(Verdict(false, "old"), again.receive(cases.getValue("alarm: orange alert"), now).verdict)
        assertEquals("red", again.active(now).single()["severity"]!!.jsonPrimitive.content)
        assertTrue(again.active(now.plusDays(2)).isEmpty()) // expired alerts are not in force
    }

    @Test
    fun packKeysAreNeverTrustedForAlerts() {
        val keys = AlertInbox.trustedKeys("""{"keys": {"hzd-1": "a", "hzp-2": "b"}}""")
        assertEquals(setOf("hzd-1"), keys.keys)
        val inbox = AlertInbox(file(), trusted)
        assertEquals(Verdict(false, "unknown key"), inbox.receive(cases.getValue("signed with the pack key"), now).verdict)
        assertEquals(Verdict(false, "bad signature"), inbox.receive(cases.getValue("forged"), now).verdict)
        assertEquals(Verdict(false, "malformed"), inbox.receive(JsonObject(emptyMap()), now).verdict)
    }
}
