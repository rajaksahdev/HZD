package org.hazardlens.gateway

import android.app.Activity
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import kotlin.concurrent.thread

/** The radio's answer for one text, reported to the bridge (POST /gateway/sent). */
class SentReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        val id = intent.getIntExtra("id", -1)
        if (id < 0) return
        val ok = resultCode == Activity.RESULT_OK
        val detail = if (ok) "${intent.getIntExtra("parts", 1)} part(s) sent" else "radio error $resultCode"
        val pending = goAsync()
        thread {
            try {
                val body = buildJsonObject { put("id", id); put("ok", ok); put("detail", detail) }
                Bridge.from(context)?.call("POST", "/gateway/sent", body.toString())
                Log.add("text #$id: ${if (ok) "sent" else "failed"} ($detail)")
            } catch (e: Exception) {
                Log.add("text #$id: report failed: ${e.message}")
            } finally {
                pending.finish()
            }
        }
    }
}
