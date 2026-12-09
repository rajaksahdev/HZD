package org.hazardlens.app

import android.app.KeyguardManager
import android.content.Context
import android.media.AudioAttributes
import android.media.MediaPlayer
import android.media.RingtoneManager
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.os.VibrationEffect
import android.os.Vibrator
import android.view.WindowManager
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.core.app.NotificationManagerCompat
import java.io.File
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import org.hazardlens.core.PackStore
import org.hazardlens.core.RoutePack

/** The sound and vibration of a ringing red alert, stopped by Acknowledge, an update or a cancel. */
object AlarmSound {
    private var player: MediaPlayer? = null
    private var vibrator: Vibrator? = null
    private var ringing: String? = null
    private val stopper = Handler(Looper.getMainLooper())
    private const val MAX_MS = 5 * 60 * 1000L // rings at most 5 minutes

    @Synchronized
    fun start(context: Context, alertId: String) {
        stop()
        ringing = alertId
        player = runCatching {
            MediaPlayer().apply {
                setAudioAttributes(AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_ALARM)
                    .setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION).build())
                setDataSource(context, RingtoneManager.getDefaultUri(RingtoneManager.TYPE_ALARM))
                isLooping = true
                prepare()
                start()
            }
        }.getOrNull()
        vibrator = (context.getSystemService(Context.VIBRATOR_SERVICE) as? Vibrator)?.also {
            it.vibrate(VibrationEffect.createWaveform(longArrayOf(0, 800, 400, 800, 400), 0))
        }
        stopper.postDelayed({ stop() }, MAX_MS)
    }

    @Synchronized
    fun stop() {
        stopper.removeCallbacksAndMessages(null)
        player?.runCatching { stop(); release() }
        player = null
        vibrator?.cancel()
        vibrator = null
        ringing = null
    }

    @Synchronized
    fun stopFor(alertId: String?) {
        if (alertId != null && alertId == ringing) stop()
    }
}

/**
 * The full-screen alarm for a red alert (Stage 37): over the lock screen, ringing on the alarm
 * stream until Acknowledge (at most 5 minutes). Shows the TEST banner, the wording, the signed
 * level, place and expiry, and the nearest safe place from the held route pack when the owner
 * saved a cell (Stages 35-36). It shows; it decides nothing.
 */
class AlarmActivity : ComponentActivity() {
    companion object {
        const val EXTRA_ALERT = "alert"
        const val EXTRA_TITLE = "title"
        const val EXTRA_BODY = "body"
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O_MR1) {
            setShowWhenLocked(true)
            setTurnScreenOn(true)
            getSystemService(KeyguardManager::class.java)?.requestDismissKeyguard(this, null)
        } else {
            @Suppress("DEPRECATION")
            window.addFlags(WindowManager.LayoutParams.FLAG_SHOW_WHEN_LOCKED or WindowManager.LayoutParams.FLAG_TURN_SCREEN_ON)
        }
        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        val alert = intent.getStringExtra(EXTRA_ALERT)?.let { Json.parseToJsonElement(it).jsonObject }
        val alertId = alert?.get("alert_id")?.jsonPrimitive?.content ?: ""
        AlarmSound.start(this, alertId)
        val route = alert?.let { nearestRoute(it) }
        setContent {
            MaterialTheme {
                Column(
                    Modifier.fillMaxSize().background(Color(0xFF7F0000)).padding(bottom = 24.dp),
                    verticalArrangement = Arrangement.spacedBy(16.dp),
                ) {
                    TestBanner()
                    Column(Modifier.padding(horizontal = 20.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
                        Text(intent.getStringExtra(EXTRA_TITLE) ?: "Red alert", color = Color.White, fontSize = 28.sp, fontWeight = FontWeight.Bold)
                        Text(intent.getStringExtra(EXTRA_BODY) ?: "", color = Color.White, fontSize = 20.sp)
                        alert?.let {
                            Text(
                                "Signed: ${it["severity"]?.jsonPrimitive?.content} ${it["hazard"]?.jsonPrimitive?.content}, " +
                                    "ward ${it["ward_id"]?.jsonPrimitive?.content}, until ${it["expires_at"]?.jsonPrimitive?.content}",
                                color = Color(0xFFFFCDD2),
                            )
                        }
                        Text(route ?: "No route pack or cell saved on this phone: follow official instructions.", color = Color.White, fontSize = 18.sp)
                        // Stage 39: acknowledge and open the offline map along the route.
                        Button(
                            onClick = {
                                AlarmSound.stop()
                                NotificationManagerCompat.from(this@AlarmActivity).cancel(alertId, 37)
                                openEscape(this@AlarmActivity, alert?.let { profileFor(it) }, fromAlarm = true)
                                finish()
                            },
                            colors = ButtonDefaults.buttonColors(containerColor = Color(0xFF1B7F3B), contentColor = Color.White),
                            modifier = Modifier.fillMaxWidth(),
                        ) { Text("Show the way", fontSize = 20.sp, fontWeight = FontWeight.Bold) }
                        Button(
                            onClick = {
                                AlarmSound.stop()
                                NotificationManagerCompat.from(this@AlarmActivity).cancel(alertId, 37)
                                finish()
                            },
                            colors = ButtonDefaults.buttonColors(containerColor = Color.White, contentColor = Color(0xFF7F0000)),
                            modifier = Modifier.fillMaxWidth(),
                        ) { Text("Acknowledge", fontSize = 20.sp, fontWeight = FontWeight.Bold) }
                        // Stage 40: answer from the alarm, when this phone checked in.
                        if (CheckIn.device(this@AlarmActivity) != null && alertId.isNotEmpty()) {
                            Row(horizontalArrangement = Arrangement.spacedBy(12.dp), modifier = Modifier.fillMaxWidth()) {
                                Button(
                                    onClick = { answer(alertId, "safe") },
                                    colors = ButtonDefaults.buttonColors(containerColor = Color(0xFF1B5E20), contentColor = Color.White),
                                    modifier = Modifier.weight(1f),
                                ) { Text("I am safe", fontSize = 18.sp) }
                                Button(
                                    onClick = { answer(alertId, "help") },
                                    colors = ButtonDefaults.buttonColors(containerColor = Color(0xFFFFEB3B), contentColor = Color.Black),
                                    modifier = Modifier.weight(1f),
                                ) { Text("I need help", fontSize = 18.sp, fontWeight = FontWeight.Bold) }
                            }
                        }
                    }
                }
            }
        }
    }

    private fun answer(alertId: String, status: String) {
        AlarmSound.stop()
        Thread {
            val line = CheckIn.answer(this, alertId, status)
            runOnUiThread { android.widget.Toast.makeText(this, line, android.widget.Toast.LENGTH_LONG).show() }
        }.start()
    }

    /** The hazard profile for an alert: flood or landslide routes when the pack has them. */
    private fun profileFor(alert: kotlinx.serialization.json.JsonObject): String =
        alert["hazard"]?.jsonPrimitive?.content?.takeIf { it == "flood" || it == "landslide" } ?: "none"

    /** The nearest safe place for the saved cell, from the held (checked) route pack. */
    private fun nearestRoute(alert: kotlinx.serialization.json.JsonObject): String? {
        val prefs = getSharedPreferences("hazardlens", MODE_PRIVATE)
        val region = prefs.getString("region", null) ?: return null
        val cell = prefs.getString("cell", null)?.takeIf { it.isNotBlank() } ?: return null
        val trusted = PackStore.trustedKeys(assets.open("pack_keys.json").bufferedReader().readText())
        val store = PackStore(File(filesDir, "packs"), trusted)
        if (!store.status(region, java.time.OffsetDateTime.now()).ok) return null
        val pack = store.held(region) ?: return null
        val hazard = alert["hazard"]?.jsonPrimitive?.content ?: "none"
        val profiles = pack["profiles"]?.jsonArray?.map { it.jsonPrimitive.content } ?: emptyList()
        val profile = if (hazard in profiles) hazard else "none"
        val routes = RoutePack.routes(pack, cell, profile)
        val r = routes.firstOrNull { it.kind == "shelter" } ?: routes.firstOrNull() ?: return null
        val place = (pack["places"] as? JsonArray)?.getOrNull(r.place)?.jsonArray
        val name = place?.getOrNull(1)?.jsonPrimitive?.content?.takeIf { it != "null" } ?: "a safe place"
        val label = if (r.kind == "least_exposed") "Least exposed (NOT safe by the rule)" else "Nearest safe place"
        return "$label: $name, ${r.km} km, about ${r.minutes} min on foot" +
            (if (r.flaggedM > 0) " (${r.flaggedM} m on a hazardous road)" else "")
    }

    override fun onDestroy() {
        if (isFinishing) AlarmSound.stop()
        super.onDestroy()
    }
}
