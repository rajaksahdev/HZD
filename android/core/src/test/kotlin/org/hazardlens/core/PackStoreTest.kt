package org.hazardlens.core

import java.io.ByteArrayOutputStream
import java.nio.file.Files
import java.time.OffsetDateTime
import java.util.zip.GZIPOutputStream
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import org.junit.jupiter.api.Assertions.assertEquals
import org.junit.jupiter.api.Assertions.assertFalse
import org.junit.jupiter.api.Assertions.assertNull
import org.junit.jupiter.api.Assertions.assertTrue
import org.junit.jupiter.api.Test

class PackStoreTest {
    private val v = Json.parseToJsonElement(javaClass.getResource("/vectors.json")!!.readText()).jsonObject
    private val trusted = v.getValue("pack_trusted").jsonObject.mapValues { it.value.jsonPrimitive.content }
    private val cases = v.getValue("packs").jsonArray.associate {
        it.jsonObject.getValue("name").jsonPrimitive.content to it.jsonObject.getValue("pack").jsonObject
    }
    private val now = OffsetDateTime.parse("2026-12-08T12:00:00+00:00")

    private fun gz(o: JsonObject): ByteArray {
        val out = ByteArrayOutputStream()
        GZIPOutputStream(out).use { it.write(o.toString().toByteArray()) }
        return out.toByteArray()
    }

    private fun store(): PackStore = PackStore(Files.createTempDirectory("packs").toFile(), trusted)

    @Test
    fun keepsAGenuinePackAndRefusesARepeat() {
        val s = store()
        assertNull(s.held("mumbai"))
        assertEquals(Verdict(true, "accepted"), s.offer("mumbai", gz(cases.getValue("genuine")), now))
        assertEquals(3, s.heldSequence("mumbai"))
        assertEquals(Verdict(false, "repeat"), s.offer("mumbai", gz(cases.getValue("genuine")), now))
        assertEquals(Verdict(true, "accepted"), s.status("mumbai", now))
    }

    @Test
    fun aBadDownloadNeverReplacesTheHeldPack() {
        val s = store()
        s.offer("mumbai", gz(cases.getValue("genuine")), now)
        for (bad in listOf("tampered walking time", "unknown key", "signed with the alert key")) {
            assertFalse(s.offer("mumbai", gz(cases.getValue(bad)), now).ok, bad)
        }
        assertEquals(Verdict(false, "not a route pack"), s.offer("mumbai", "garbage".toByteArray(), now))
        assertEquals(Verdict(false, "wrong region"), s.offer("sikkim", gz(cases.getValue("genuine")), now))
        assertEquals(cases.getValue("genuine"), s.held("mumbai"))
    }

    @Test
    fun anExpiredHeldPackIsReported() {
        val s = store()
        s.offer("mumbai", gz(cases.getValue("genuine")), now)
        assertEquals(Verdict(false, "expired"), s.status("mumbai", now.plusDays(31)))
    }

    @Test
    fun onlyPackKeysAreTrusted() {
        val keys = PackStore.trustedKeys("""{"keys": {"hzp-1": "a", "hzd-2": "b"}, "note": "x"}""")
        assertEquals(setOf("hzp-1"), keys.keys)
    }

    @Test
    fun regionNamesCannotEscapeTheFolder() {
        val s = store()
        val e = runCatching { s.held("../secrets") }.exceptionOrNull()
        assertTrue(e is IllegalArgumentException)
    }
}
