package org.hazardlens.core

import java.time.OffsetDateTime
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.longOrNull

/**
 * What a phone does with a signed alert message, as relay/device.py `Phone.check` (Stage 21):
 * it must parse as an alert (schema of api/schemas.py `Alert`, no extra fields), be signed by an
 * alert key the app ships (never a route pack key), not be expired, and be newer than the message
 * the phone holds for that alert. A cancel ends an alert for good. Alerts stay TEST unless the
 * server says otherwise; this check does not change that.
 */
class AlertPhone(held: Map<String, Long> = emptyMap(), ended: Set<String> = emptySet()) {
    private val held = HashMap(held)
    private val ended = HashSet(ended)

    /** What the phone remembers, so a restart cannot be used to replay an old message. */
    fun heldSequences(): Map<String, Long> = HashMap(held)
    fun endedAlerts(): Set<String> = HashSet(ended)

    fun check(body: Any?, trusted: Map<String, String>, now: OffsetDateTime): Verdict {
        val alert = parse(body) ?: return Verdict(false, "malformed")
        if (alert.keyId !in trusted) return Verdict(false, "unknown key")
        if (!Signatures.verify(trusted.getValue(alert.keyId), body as JsonObject)) {
            return Verdict(false, "bad signature")
        }
        if (!alert.expiresAt.isAfter(now)) return Verdict(false, "expired")
        val newest = held[alert.alertId] ?: 0L
        if (alert.sequence == newest) return Verdict(false, "repeat")
        if (alert.sequence < newest || alert.alertId in ended) return Verdict(false, "old")
        held[alert.alertId] = alert.sequence
        if (alert.messageType == "cancel") ended.add(alert.alertId)
        return Verdict(true, "accepted")
    }

    private data class Alert(
        val alertId: String, val keyId: String, val sequence: Long, val messageType: String,
        val expiresAt: OffsetDateTime,
    )

    companion object {
        private val REQUIRED = setOf(
            "alert_id", "key_id", "sequence", "hazard", "ward_id", "severity", "issued_at",
            "expires_at", "trust", "action_code",
        )
        private val OPTIONAL = setOf("schema_version", "message_type", "is_test", "onset", "run_id", "signature")
        private val ENUMS = mapOf(
            "message_type" to setOf("alert", "update", "cancel"),
            "hazard" to setOf("rain", "flood", "heat", "landslide"),
            "severity" to setOf("green", "yellow", "orange", "red"),
            "trust" to setOf("high", "medium", "low"),
        )

        private fun parse(body: Any?): Alert? {
            if (body !is JsonObject) return null
            if (!body.keys.containsAll(REQUIRED) || (body.keys - REQUIRED - OPTIONAL).isNotEmpty()) return null
            fun s(k: String): String? = (body[k] as? JsonPrimitive)?.takeIf { it.isString }?.content
            fun time(k: String): OffsetDateTime? = s(k)?.let { runCatching { OffsetDateTime.parse(it) }.getOrNull() }
            for (k in listOf("alert_id", "key_id", "ward_id", "action_code")) if (s(k) == null) return null
            for ((k, allowed) in ENUMS) {
                val v = body[k] ?: continue
                if (v is JsonNull && k == "message_type") return null
                if (s(k) !in allowed) return null
            }
            val seq = (body["sequence"] as? JsonPrimitive)?.takeIf { !it.isString }?.longOrNull ?: return null
            if (seq < 1) return null
            val issued = time("issued_at") ?: return null
            val expires = time("expires_at") ?: return null
            if (!expires.isAfter(issued)) return null
            body["is_test"]?.let { if ((it as? JsonPrimitive)?.booleanOrNull == null) return null }
            for (k in listOf("onset", "run_id", "signature", "schema_version")) {
                val v = body[k] ?: continue
                if (v !is JsonNull && s(k) == null) return null
            }
            if (body["onset"] != null && body["onset"] !is JsonNull && time("onset") == null) return null
            return Alert(s("alert_id")!!, s("key_id")!!, seq, s("message_type") ?: "alert", expires)
        }
    }
}
