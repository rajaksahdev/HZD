package org.hazardlens.app

import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.media.AudioAttributes
import android.media.RingtoneManager
import android.os.Build
import android.util.Log
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import java.io.File
import java.time.OffsetDateTime
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import org.hazardlens.core.AlertInbox
import org.hazardlens.core.Decision
import org.hazardlens.core.Verdict

/**
 * Stage 37: the one way an alert reaches the screen. Firebase, the pull from the API and (later)
 * a relay hop all hand the signed message here; AlertInbox checks it (alert key, signature,
 * expiry, newer sequence, remembered across restarts) and AlarmRule decides from the signed
 * fields: red rings the full-screen alarm, anything else is a notification, a cancel clears.
 * The display text is shown only for a message that passed, and never decides anything.
 */
object AlarmCenter {
    private const val TAG = "HazardLensAlarm"
    const val CHANNEL_ALARM = "hazard_alarm"
    const val CHANNEL_ALERTS = "hazard_alerts"
    private const val ID = 37 // one notification per alert, told apart by the alert id as tag

    @Volatile private var inbox: AlertInbox? = null

    fun inbox(context: Context): AlertInbox = inbox ?: synchronized(this) {
        inbox ?: AlertInbox(
            File(context.filesDir, "alerts/inbox.json"),
            AlertInbox.trustedKeys(context.assets.open("alert_keys.json").bufferedReader().readText()),
        ).also { inbox = it }
    }

    fun channels(context: Context) {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.O) return
        val nm = context.getSystemService(NotificationManager::class.java)
        val alarm = NotificationChannel(CHANNEL_ALARM, "Red alerts (alarm)", NotificationManager.IMPORTANCE_HIGH).apply {
            description = "Red alerts ring like an alarm, even on silent if you allow it. TEST until the service is live."
            setSound(
                RingtoneManager.getDefaultUri(RingtoneManager.TYPE_ALARM),
                AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_ALARM)
                    .setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION).build(),
            )
            enableVibration(true)
            vibrationPattern = longArrayOf(0, 800, 400, 800, 400, 800)
            setBypassDnd(true) // takes effect only if the owner granted Do Not Disturb access
            lockscreenVisibility = NotificationCompat.VISIBILITY_PUBLIC
        }
        val alerts = NotificationChannel(CHANNEL_ALERTS, "Alerts", NotificationManager.IMPORTANCE_HIGH).apply {
            description = "Orange alerts, updates and all-clears."
        }
        nm.createNotificationChannels(listOf(alarm, alerts))
    }

    /**
     * Stage 38: the wards of this phone's own cell, from the signed map in the held route pack.
     * null when the phone does not know (no cell saved, no checked pack, or a pack without a
     * map): then every alert of the region counts. The cell never leaves the phone.
     */
    fun myAreas(context: Context): Set<String>? {
        val prefs = context.getSharedPreferences("hazardlens", Context.MODE_PRIVATE)
        val region = prefs.getString("region", null) ?: return null
        val cell = prefs.getString("cell", null)?.takeIf { it.isNotBlank() } ?: return null
        val trusted = org.hazardlens.core.PackStore.trustedKeys(context.assets.open("pack_keys.json").bufferedReader().readText())
        val store = org.hazardlens.core.PackStore(File(context.filesDir, "packs"), trusted)
        if (!store.status(region, OffsetDateTime.now()).ok) return null
        val pack = store.held(region) ?: return null
        if (pack["areas"] == null) return null
        return org.hazardlens.core.RoutePack.areasOf(pack, cell)
    }

    /** Hand over one signed alert message (JSON text) and its optional display text. */
    fun handle(context: Context, alertJson: String, textJson: String?, source: String): Decision {
        val body = runCatching { Json.parseToJsonElement(alertJson) }.getOrNull()
            ?: return Decision(Verdict(false, "malformed"), null, null)
        val decision = inbox(context).receive(body, OffsetDateTime.now(), myAreas(context))
        Log.i(TAG, "$source: ${decision.verdict.reason} ${decision.action ?: ""} ${decision.alertId ?: ""}")
        if (!decision.verdict.ok) return decision
        if (decision.action == "elsewhere") return decision // Stage 38: for another ward; checked, not shown
        val alert = body.jsonObject
        // Stage 40: a phone that checked in confirms what it showed, so no backup SMS is needed.
        alert["sequence"]?.jsonPrimitive?.content?.toIntOrNull()?.let { seq ->
            CheckIn.receipt(context, decision.alertId!!, seq, source)
        }
        val shown = Shown.of(alert, textJson)
        when (decision.action) {
            "ring" -> ring(context, decision.alertId!!, alert, shown)
            "notify" -> notify(context, decision.alertId!!, shown, CHANNEL_ALERTS)
            "clear" -> {
                AlarmSound.stop()
                NotificationManagerCompat.from(context).cancel(decision.alertId, ID)
                notify(context, decision.alertId!! + ":ended", shown, CHANNEL_ALERTS)
            }
        }
        if (decision.action != "ring") AlarmSound.stopFor(decision.alertId)
        return decision
    }

    private fun ring(context: Context, alertId: String, alert: JsonObject, shown: Shown) {
        val open = Intent(context, AlarmActivity::class.java).apply {
            addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP)
            putExtra(AlarmActivity.EXTRA_ALERT, alert.toString())
            putExtra(AlarmActivity.EXTRA_TITLE, shown.title)
            putExtra(AlarmActivity.EXTRA_BODY, shown.body)
        }
        val pending = PendingIntent.getActivity(
            context, alertId.hashCode(), open, PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )
        val n = NotificationCompat.Builder(context, CHANNEL_ALARM)
            .setSmallIcon(android.R.drawable.stat_sys_warning)
            .setContentTitle(shown.title)
            .setContentText(shown.body)
            .setStyle(NotificationCompat.BigTextStyle().bigText(shown.body))
            .setCategory(NotificationCompat.CATEGORY_ALARM)
            .setPriority(NotificationCompat.PRIORITY_MAX)
            .setOngoing(true)
            .setContentIntent(pending)
            .setFullScreenIntent(pending, true)
            .build()
        n.flags = n.flags or android.app.Notification.FLAG_INSISTENT // sound repeats until seen
        post(context, alertId, n)
        // In the foreground (or where the full-screen intent is allowed) the alarm screen opens.
        runCatching { context.startActivity(open) }
    }

    private fun notify(context: Context, tag: String, shown: Shown, channel: String) {
        val n = NotificationCompat.Builder(context, channel)
            .setSmallIcon(android.R.drawable.stat_sys_warning)
            .setContentTitle(shown.title)
            .setContentText(shown.body)
            .setStyle(NotificationCompat.BigTextStyle().bigText(shown.body))
            .setPriority(NotificationCompat.PRIORITY_HIGH)
            .setAutoCancel(true)
            .build()
        post(context, tag, n)
    }

    private fun post(context: Context, tag: String, n: android.app.Notification) {
        try {
            NotificationManagerCompat.from(context).notify(tag, ID, n)
        } catch (e: SecurityException) { // notifications not allowed yet
            Log.w(TAG, "notification refused: ${e.message}")
        }
    }

    /** What the person reads: the server's wording if given, else built from the signed fields. */
    data class Shown(val title: String, val body: String) {
        companion object {
            fun of(alert: JsonObject, textJson: String?): Shown {
                fun f(k: String) = alert[k]?.jsonPrimitive?.content ?: ""
                val test = if (alert["is_test"]?.jsonPrimitive?.content != "false") "TEST · " else ""
                val text = textJson?.let { runCatching { Json.parseToJsonElement(it).jsonObject }.getOrNull() }
                val title = text?.get("title")?.jsonPrimitive?.content?.takeIf { it.isNotBlank() }
                    ?: "$test${f("severity").uppercase()} ${f("hazard")} alert · ward ${f("ward_id")}"
                val body = text?.get("body")?.jsonPrimitive?.content?.takeIf { it.isNotBlank() }
                    ?: if (f("message_type") == "cancel") "The alert has ended." else "Until ${f("expires_at")}. Follow official instructions."
                return Shown(if (test.isNotEmpty() && !title.startsWith("TEST")) test + title else title, body)
            }
        }
    }
}
