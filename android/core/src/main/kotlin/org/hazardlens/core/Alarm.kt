package org.hazardlens.core

import java.io.File
import java.time.OffsetDateTime
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.long
import kotlinx.serialization.json.put

/**
 * What a phone does with an alert it has accepted: relay/alarm.py (Stage 37, decided
 * 2026-12-08). Only red rings the full-screen alarm; anything else is a notification; a cancel
 * clears it. Decided from the signed fields only, never from the display text.
 *
 * Stage 38: alerts come to every phone of a region; `areas` are the wards of the phone's own
 * cell (null: unknown, then every alert counts). An alert for other areas is "elsewhere" unless
 * the phone already shows it (`held`), so updates and cancels follow a phone that moved.
 */
object AlarmRule {
    val RING_LEVELS = setOf("red")

    fun action(body: JsonObject, areas: Set<String>? = null, held: Boolean = false): String {
        val ward = (body["ward_id"] as? JsonPrimitive)?.content
        if (areas != null && !held && ward !in areas) return "elsewhere"
        val type = (body["message_type"] as? JsonPrimitive)?.content ?: "alert"
        if (type == "cancel") return "clear"
        return if ((body["severity"] as? JsonPrimitive)?.content in RING_LEVELS) "ring" else "notify"
    }
}

data class Decision(val verdict: Verdict, val action: String?, val alertId: String?)

/**
 * The phone's alert inbox: AlertPhone.check, then AlarmRule, with what it remembers (newest
 * sequence per alert, cancelled alerts, the latest accepted message of each alert) kept in
 * `file`, so a message refused before a restart is refused after it too. Only alert keys
 * (hzd-) are trusted, never route pack keys. The same path serves Firebase, the pull from the
 * API and a relay hop: there is no other way in.
 */
class AlertInbox(private val file: File, trusted: Map<String, String>) {
    private val trusted = trusted.filterKeys { it.startsWith(KEY_PREFIX) }
    private val latest = LinkedHashMap<String, JsonObject>()
    private val phone: AlertPhone

    init {
        val saved = runCatching { Json.parseToJsonElement(file.readText()).jsonObject }.getOrNull()
        val held = saved?.get("held")?.jsonObject?.mapValues { it.value.jsonPrimitive.long } ?: emptyMap()
        val ended = saved?.get("ended")?.jsonArray?.map { it.jsonPrimitive.content }?.toSet() ?: emptySet()
        saved?.get("latest")?.jsonObject?.forEach { (k, v) -> latest[k] = v.jsonObject }
        phone = AlertPhone(held, ended)
    }

    @Synchronized
    fun receive(body: Any?, now: OffsetDateTime, areas: Set<String>? = null): Decision {
        val verdict = phone.check(body, trusted, now)
        if (!verdict.ok) return Decision(verdict, null, null)
        val alert = body as JsonObject
        val id = alert.getValue("alert_id").jsonPrimitive.content
        val action = AlarmRule.action(alert, areas, held = id in latest)
        when (action) {
            "clear" -> latest.remove(id)
            "elsewhere" -> Unit // checked and remembered (sequence), but not shown
            else -> latest[id] = alert
        }
        save()
        return Decision(verdict, action, id)
    }

    /** Alerts in force: the latest accepted message of each, not cancelled, not expired. */
    @Synchronized
    fun active(now: OffsetDateTime): List<JsonObject> = latest.values.filter {
        OffsetDateTime.parse(it.getValue("expires_at").jsonPrimitive.content).isAfter(now)
    }

    private fun save() {
        val state = buildJsonObject {
            put("held", JsonObject(phone.heldSequences().mapValues { JsonPrimitive(it.value) }))
            put("ended", JsonArray(phone.endedAlerts().sorted().map { JsonPrimitive(it) }))
            put("latest", JsonObject(latest))
        }
        file.parentFile?.mkdirs()
        val tmp = File(file.path + ".part")
        tmp.writeText(state.toString())
        if (!tmp.renameTo(file)) {
            file.delete()
            tmp.renameTo(file)
        }
    }

    companion object {
        const val KEY_PREFIX = "hzd-"

        /** The app's alert trust store (assets/alert_keys.json, from scripts/android_vectors.py). */
        fun trustedKeys(text: String): Map<String, String> =
            Json.parseToJsonElement(text).jsonObject.getValue("keys").jsonObject
                .mapValues { it.value.jsonPrimitive.content }
                .filterKeys { it.startsWith(KEY_PREFIX) }
    }
}
