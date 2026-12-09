package org.hazardlens.app

import android.content.Context
import android.util.Log
import java.net.HttpURLConnection
import java.net.URL
import kotlin.concurrent.thread
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.put

/**
 * Stage 40, opt-in check-ins. Only after the owner agrees, the phone registers its wards (not its
 * place) and gets a random device id and secret (the server keeps only a hash of the secret).
 * Then it confirms each alert it showed (a receipt: no receipt within 3 min for red, 10 for
 * orange, and the server texts the optional backup number), and the owner can answer "safe" or
 * "need help". Only "need help" carries the phone's res-8 cell, so responders know where to go.
 */
object CheckIn {
    private const val TAG = "HazardLensCheckIn"
    private const val PREFS = "checkin"

    data class Device(val api: String, val id: String, val secret: String, val wards: List<String>, val sms: String?)

    fun device(context: Context): Device? {
        val p = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
        val id = p.getString("device_id", null) ?: return null
        return Device(
            p.getString("api", null) ?: return null, id, p.getString("secret", null) ?: return null,
            p.getString("wards", "")!!.split(",").filter { it.isNotBlank() }, p.getString("sms", null),
        )
    }

    /** Register (consent given on screen). Returns a line for the screen. */
    fun register(context: Context, api: String, wards: Set<String>, lang: String, sms: String?): String {
        val body = buildJsonObject {
            put("wards", buildJsonArray { wards.sorted().forEach { add(JsonPrimitive(it)) } })
            put("lang", lang)
            put("consent", true)
            put("test", true)
            if (!sms.isNullOrBlank()) put("sms", sms.trim())
        }
        val (code, out) = post("$api/v1/checkin/register", body)
        if (code != 200 || out == null) return "Could not check in ($code): ${(out?.get("detail") as? JsonPrimitive)?.content ?: "check the number and wards"}"
        fun f(k: String) = out[k]?.jsonPrimitive?.content
        val got = out["wards"]?.jsonArray?.map { it.jsonPrimitive.content } ?: wards.toList()
        val backup = f("sms_fallback")?.takeIf { it != "null" }
        context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit()
            .putString("api", api).putString("device_id", f("device_id")).putString("secret", f("secret"))
            .putString("wards", got.joinToString(",")).putString("sms", backup).apply()
        return "Checked in for ward(s) ${got.joinToString(", ")}" + (backup?.let { ". Backup SMS to $it" } ?: "")
    }

    fun unregister(context: Context): String {
        val d = device(context) ?: return "Not checked in."
        val (code, _) = post("${d.api}/v1/checkin/unregister", creds(d))
        context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit().clear().apply()
        return if (code == 200) "Check-ins stopped; the server dropped this phone." else "Stopped here; the server said $code."
    }

    /** A shown alert is confirmed in the background; failures only mean the SMS backup may come. */
    fun receipt(context: Context, alertId: String, sequence: Int, via: String) {
        val d = device(context) ?: return
        thread(name = "checkin-receipt") {
            val body = buildJsonObject {
                creds(d).forEach { (k, v) -> put(k, v) }
                put("alert_id", alertId)
                put("sequence", sequence)
                put("via", if (via == "pull") "pull" else "push")
            }
            val (code, _) = post("${d.api}/v1/checkin/receipt", body)
            Log.i(TAG, "receipt $alertId #$sequence: $code")
        }
    }

    /** "safe" or "help" for an alert. Blocking: call off the main thread. */
    fun answer(context: Context, alertId: String, status: String): String {
        val d = device(context) ?: return "Check in first (on the main screen) to answer."
        val cell = context.getSharedPreferences("hazardlens", Context.MODE_PRIVATE).getString("cell", null)
            ?.takeIf { status == "help" && it.length in 15..16 }
        val body = buildJsonObject {
            creds(d).forEach { (k, v) -> put(k, v) }
            put("alert_id", alertId)
            put("status", status)
            if (cell != null) put("cell", cell)
        }
        val (code, out) = post("${d.api}/v1/checkin/status", body)
        return when {
            code == 200 && status == "help" -> "TEST: your call for help was sent. In danger, call 112."
            code == 200 -> "TEST: marked safe. Thank you."
            else -> "Not sent ($code): ${(out?.get("detail") as? JsonPrimitive)?.content ?: "no answer"}. Or text HELP / SAFE to the alert number."
        }
    }

    private fun creds(d: Device) = buildJsonObject { put("device_id", d.id); put("secret", d.secret) }

    private fun post(url: String, body: JsonObject): Pair<Int, JsonObject?> = runCatching {
        val conn = URL(url).openConnection() as HttpURLConnection
        conn.connectTimeout = 10_000
        conn.readTimeout = 20_000
        conn.requestMethod = "POST"
        conn.doOutput = true
        conn.setRequestProperty("Content-Type", "application/json")
        conn.outputStream.use { it.write(body.toString().toByteArray(Charsets.UTF_8)) }
        val code = conn.responseCode
        val text = (if (code < 400) conn.inputStream else conn.errorStream)?.use { it.readBytes().toString(Charsets.UTF_8) } ?: ""
        code to runCatching { Json.parseToJsonElement(text).jsonObject }.getOrNull()
    }.getOrElse { 0 to null }
}
