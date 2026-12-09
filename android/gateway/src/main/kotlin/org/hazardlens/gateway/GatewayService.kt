package org.hazardlens.gateway

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.Build
import android.os.IBinder
import android.telephony.SmsManager
import androidx.core.app.ServiceCompat
import kotlinx.serialization.json.int
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlin.concurrent.thread

/**
 * Asks the bridge for queued texts every [EVERY_MS] and sends them from this SIM. The result of
 * each text (SentReceiver) goes back to the bridge. The daily cap is kept by the server; the
 * phone also stops at [PHONE_CAP] texts a day in case the server is wrong.
 */
class GatewayService : Service() {
    @Volatile private var running = false

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == STOP) {
            running = false
            stopSelf()
            return START_NOT_STICKY
        }
        ServiceCompat.startForeground(
            this, 1, notification(),
            if (Build.VERSION.SDK_INT >= 34) ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE else 0,
        )
        if (!running) {
            running = true
            thread(name = "gateway-poll", isDaemon = true) { loop() }
        }
        return START_STICKY
    }

    override fun onDestroy() {
        running = false
        super.onDestroy()
    }

    private fun loop() {
        Log.add("started")
        while (running) {
            runCatching { poll() }.onFailure { Log.add("poll failed: ${it.message}") }
            Thread.sleep(EVERY_MS)
        }
        Log.add("stopped")
    }

    private fun poll() {
        val bridge = Bridge.from(this) ?: run { Log.add("not paired: no key"); return }
        val room = PHONE_CAP - sentToday(this)
        if (room <= 0) {
            Log.add("phone cap reached ($PHONE_CAP today)")
            return
        }
        val texts = bridge.call("POST", "/gateway/outbox", """{"max":${minOf(5, room)}}""")
            .getValue("texts").jsonArray
        for (t in texts) {
            val o = t.jsonObject
            val id = o.getValue("id").jsonPrimitive.int
            send(id, o.getValue("to").jsonPrimitive.content, o.getValue("body").jsonPrimitive.content)
        }
    }

    private fun send(id: Int, to: String, body: String) {
        val sms = if (Build.VERSION.SDK_INT >= 31) getSystemService(SmsManager::class.java) else @Suppress("DEPRECATION") SmsManager.getDefault()
        val parts = sms.divideMessage(body)
        val done = PendingIntent.getBroadcast(
            this, id,
            Intent(this, SentReceiver::class.java).putExtra("id", id).putExtra("parts", parts.size),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )
        // Only the last part reports back: the text counts as sent when all of it went out.
        val sent = ArrayList(List(parts.size) { i -> if (i == parts.size - 1) done else null })
        sms.sendMultipartTextMessage(to, null, parts, sent, null)
        countSent(this)
        Log.add("text #$id: ${parts.size} part(s) handed to the radio")
    }

    private fun notification(): Notification {
        val nm = getSystemService(NotificationManager::class.java)
        nm.createNotificationChannel(NotificationChannel(CHANNEL, "Gateway", NotificationManager.IMPORTANCE_LOW))
        val open = PendingIntent.getActivity(this, 0, Intent(this, MainActivity::class.java), PendingIntent.FLAG_IMMUTABLE)
        return Notification.Builder(this, CHANNEL)
            .setSmallIcon(android.R.drawable.stat_notify_chat)
            .setContentTitle("HazardLens SMS gateway (TEST)")
            .setContentText("Sending queued TEST texts from this SIM")
            .setContentIntent(open)
            .setOngoing(true)
            .build()
    }

    companion object {
        const val STOP = "org.hazardlens.gateway.STOP"
        const val EVERY_MS = 15_000L
        const val PHONE_CAP = 95
        private const val CHANNEL = "gateway"

        private fun day() = java.time.LocalDate.now().toString()

        fun sentToday(context: Context): Int {
            val p = context.getSharedPreferences("gateway", Context.MODE_PRIVATE)
            return if (p.getString("day", null) == day()) p.getInt("sent", 0) else 0
        }

        @Synchronized
        fun countSent(context: Context) {
            val n = sentToday(context) + 1
            context.getSharedPreferences("gateway", Context.MODE_PRIVATE).edit()
                .putString("day", day()).putInt("sent", n).apply()
        }
    }
}
