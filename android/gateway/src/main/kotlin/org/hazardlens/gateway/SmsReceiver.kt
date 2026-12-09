package org.hazardlens.gateway

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.provider.Telephony
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import java.time.Instant
import kotlin.concurrent.thread

/**
 * A text to this SIM goes to the bridge (POST /gateway/inbound), which reads SAFE / HELP and
 * answers only people who subscribed. Parts of one long text are joined first.
 */
class SmsReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        if (intent.action != Telephony.Sms.Intents.SMS_RECEIVED_ACTION) return
        val parts = Telephony.Sms.Intents.getMessagesFromIntent(intent) ?: return
        if (parts.isEmpty()) return
        val from = parts[0].originatingAddress ?: return
        val body = parts.joinToString("") { it.messageBody ?: "" }
        val at = Instant.ofEpochMilli(parts[0].timestampMillis).toString()
        val pending = goAsync()
        thread {
            try {
                val json = buildJsonObject { put("from", from); put("body", body); put("received_at", at) }
                val out = Bridge.from(context)?.call("POST", "/gateway/inbound", json.toString())
                Log.add("reply in: ${out?.get("verdict") ?: "not paired"}")
            } catch (e: Exception) {
                Log.add("reply in: hand-over failed: ${e.message}")
            } finally {
                pending.finish()
            }
        }
    }
}
