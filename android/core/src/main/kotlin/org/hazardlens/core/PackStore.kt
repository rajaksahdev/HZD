package org.hazardlens.core

import java.io.File
import java.time.OffsetDateTime
import java.util.zip.GZIPInputStream
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.int
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive

/**
 * The route packs a phone keeps, one per region, in `dir`. A downloaded pack replaces the held
 * one only when it passes RoutePack.check against the held sequence; anything else is refused and
 * the held pack stays (offline, a phone must never lose the routes it has to a bad download).
 * The held pack is checked again on every load, so a pack that has expired is reported, not used.
 */
class PackStore(
    private val dir: File,
    private val trusted: Map<String, String>,
    private val format: String = RoutePack.FORMAT, // Stage 39: RoutePack.MAP_FORMAT for base maps
) {
    private fun file(region: String): File {
        require(Regex("^[a-z0-9_]{1,32}$").matches(region)) { "bad region name" }
        return File(dir, "$region.json.gz")
    }

    fun held(region: String): JsonObject? =
        file(region).takeIf { it.isFile }?.let { parse(it.readBytes()) }

    fun heldSequence(region: String): Int =
        held(region)?.get("sequence")?.jsonPrimitive?.int ?: 0

    /** Check a downloaded gzip pack; keep it only if accepted. */
    fun offer(region: String, gz: ByteArray, now: OffsetDateTime): Verdict {
        val pack = try {
            parse(gz)
        } catch (e: Exception) {
            return Verdict(false, if (format == RoutePack.MAP_FORMAT) "not a map pack" else "not a route pack")
        }
        if (pack["region"]?.jsonPrimitive?.content != region) return Verdict(false, "wrong region")
        val verdict = RoutePack.check(pack, trusted, now, heldSequence(region), format)
        if (verdict.ok) {
            dir.mkdirs()
            val tmp = File(dir, "$region.json.gz.part")
            tmp.writeBytes(gz)
            if (!tmp.renameTo(file(region))) {
                file(region).delete()
                tmp.renameTo(file(region))
            }
        }
        return verdict
    }

    /** The held pack's own check now (expired packs are reported, not used). */
    fun status(region: String, now: OffsetDateTime): Verdict {
        val pack = held(region) ?: return Verdict(false, "no pack")
        return RoutePack.check(pack, trusted, now, 0, format)
    }

    companion object {
        fun parse(gz: ByteArray): JsonObject =
            Json.parseToJsonElement(GZIPInputStream(gz.inputStream()).readBytes().toString(Charsets.UTF_8)).jsonObject

        /** The app's trusted keys file (assets/pack_keys.json, written by scripts/android_vectors.py). */
        fun trustedKeys(text: String): Map<String, String> =
            Json.parseToJsonElement(text).jsonObject.getValue("keys").jsonObject
                .mapValues { it.value.jsonPrimitive.content }
                .filterKeys { it.startsWith(RoutePack.KEY_PREFIX) }
    }
}
