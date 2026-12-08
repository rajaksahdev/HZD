package org.hazardlens.core

import java.time.OffsetDateTime
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.int
import kotlinx.serialization.json.intOrNull
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonPrimitive

data class Verdict(val ok: Boolean, val reason: String)

/**
 * Route packs (Stage 35), checked as models/route_pack.py `check` does. A phone keeps the pack it
 * has whenever a new one fails. Trusted keys are route pack keys only (hzp-), never alert keys.
 */
object RoutePack {
    const val FORMAT = "hazardlens.route_pack"
    const val FORMAT_VERSION = 1
    const val KEY_PREFIX = "hzp-"
    const val MAP_FORMAT = "hazardlens.map_pack" // Stage 39: same key and check, its own format
    private val KINDS = mapOf(FORMAT to "route pack", MAP_FORMAT to "map pack")

    fun check(
        pack: Any?, trusted: Map<String, String>, now: OffsetDateTime, lastSequence: Int = 0,
        format: String = FORMAT,
    ): Verdict {
        if (pack !is JsonObject || str(pack, "format") != format) return Verdict(false, "not a ${KINDS[format] ?: "pack"}")
        if ((pack["format_version"] as? JsonPrimitive)?.intOrNull != FORMAT_VERSION) {
            return Verdict(false, "unknown format version")
        }
        val kid = str(pack, "key_id")
        if (kid == null || !kid.startsWith(KEY_PREFIX) || kid !in trusted) return Verdict(false, "unknown key")
        if (!Signatures.verify(trusted.getValue(kid), pack)) return Verdict(false, "bad signature")
        val expires: OffsetDateTime
        val seq: Int
        try {
            expires = OffsetDateTime.parse(str(pack, "expires_at"))
            seq = pack.getValue("sequence").jsonPrimitive.int
        } catch (e: RuntimeException) {
            return Verdict(false, "malformed")
        }
        if (!expires.isAfter(now)) return Verdict(false, "expired")
        if (seq == lastSequence) return Verdict(false, "repeat")
        if (seq < lastSequence) return Verdict(false, "old")
        return Verdict(true, "accepted")
    }

    /** Stage 38: the area ids (Mumbai wards) a res-8 cell overlaps, from the pack's signed map. */
    fun areasOf(pack: JsonObject, cell: String): Set<String> =
        (pack["areas"] as? JsonObject)?.filter { (_, cells) ->
            cells.jsonArray.any { it.jsonPrimitive.content == cell }
        }?.keys ?: emptySet()

    /** The whole line (lat, lon) of a route, following the fragments, as models/route_pack.py `unroll`. */
    fun unroll(pack: JsonObject, start: Int): List<Pair<Double, Double>> {
        val lines = pack.getValue("lines").jsonArray
        val pts = ArrayList<Pair<Double, Double>>()
        var line = start
        var pos = 0
        while (line >= 0) {
            val f = lines[line].jsonArray
            var more = Polyline.decode(f[0].jsonPrimitive.content).drop(pos)
            if (more.isNotEmpty() && pts.isNotEmpty() && more[0] == pts.last()) more = more.drop(1)
            pts.addAll(more)
            line = f[1].jsonPrimitive.int
            pos = f[2].jsonPrimitive.int
        }
        return pts
    }

    /** One route of a cell: [kind, place index, road km, minutes, flagged metres, line]. */
    data class Route(val kind: String, val place: Int, val km: Double, val minutes: Int, val flaggedM: Int, val line: Int)

    fun routes(pack: JsonObject, cell: String, profile: String): List<Route> {
        val rows = (pack["cells"] as? JsonObject)?.get(cell) as? JsonObject ?: return emptyList()
        val list = rows[profile] as? JsonArray ?: return emptyList()
        return list.map {
            val r = it.jsonArray
            Route(
                r[0].jsonPrimitive.content, r[1].jsonPrimitive.int, r[2].jsonPrimitive.content.toDouble(),
                r[3].jsonPrimitive.int, r[4].jsonPrimitive.int, r[5].jsonPrimitive.int,
            )
        }
    }

    private fun str(o: JsonObject, k: String): String? = (o[k] as? JsonPrimitive)?.takeIf { it.isString }?.content
}

/** Google's encoded polyline, precision 5 (about 1 m), as models/route_pack.py `decode`. */
object Polyline {
    fun decode(s: String, precision: Int = 5): List<Pair<Double, Double>> {
        val f = Math.pow(10.0, precision.toDouble())
        val out = ArrayList<Pair<Double, Double>>()
        var i = 0
        var lat = 0L
        var lon = 0L
        while (i < s.length) {
            val v = LongArray(2)
            for (n in 0..1) {
                var shift = 0
                var result = 0L
                while (true) {
                    val b = s[i++].code - 63
                    result = result or ((b and 0x1F).toLong() shl shift)
                    shift += 5
                    if (b < 0x20) break
                }
                v[n] = if (result and 1L != 0L) (result shr 1).inv() else result shr 1
            }
            lat += v[0]
            lon += v[1]
            out.add(Pair(lat / f, lon / f))
        }
        return out
    }
}
