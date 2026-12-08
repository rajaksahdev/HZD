package org.hazardlens.app

import android.Manifest
import android.app.NotificationManager
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.provider.Settings
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.material3.Button
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.core.content.ContextCompat
import com.google.android.gms.tasks.Tasks
import com.google.firebase.messaging.FirebaseMessaging
import java.net.HttpURLConnection
import java.net.URL
import java.net.URLEncoder
import java.time.OffsetDateTime
import java.util.concurrent.TimeUnit
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.put
import kotlinx.serialization.json.putJsonArray

/**
 * Stage 37 on the main screen: what the alarm needs (permissions), registering this phone for a
 * ward through Firebase, pulling alerts in force from the API (the same checked path, for when
 * Firebase is not set up or a push was missed), and the alerts the phone holds.
 */
@Composable
fun AlertsSection(api: String, region: String, cell: String) {
    val context = LocalContext.current
    val prefs = remember { context.getSharedPreferences("hazardlens", Context.MODE_PRIVATE) }
    var ward by remember { mutableStateOf(prefs.getString("ward", "K-W") ?: "K-W") }
    var status by remember { mutableStateOf("") }
    var refresh by remember { mutableIntStateOf(0) }
    val scope = rememberCoroutineScope()
    val askNotifications = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { refresh++ }

    // The alarm screen reads the saved region and cell for the nearest safe place.
    prefs.edit().putString("region", region).putString("cell", cell).apply()

    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Text("Alerts (TEST)", fontWeight = FontWeight.Bold)
        Text(permissionLine(context, refresh))
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            if (Build.VERSION.SDK_INT >= 33) {
                OutlinedButton(onClick = { askNotifications.launch(Manifest.permission.POST_NOTIFICATIONS) }) { Text("Notifications") }
            }
            if (Build.VERSION.SDK_INT >= 34) {
                OutlinedButton(onClick = {
                    context.startActivity(Intent(Settings.ACTION_MANAGE_APP_USE_FULL_SCREEN_INTENT, Uri.parse("package:${context.packageName}")))
                }) { Text("Full screen") }
            }
            OutlinedButton(onClick = {
                context.startActivity(Intent(Settings.ACTION_NOTIFICATION_POLICY_ACCESS_SETTINGS))
            }) { Text("Ring on silent") }
        }
        OutlinedTextField(ward, { ward = it.trim().uppercase(); prefs.edit().putString("ward", ward).apply() },
            label = { Text("Ward (Mumbai, e.g. K-W)") }, modifier = Modifier.fillMaxWidth())
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Button(onClick = {
                scope.launch {
                    status = "Registering…"
                    status = withContext(Dispatchers.IO) { register(api, ward) }
                }
            }) { Text("Register") }
            Button(onClick = {
                scope.launch {
                    status = "Checking…"
                    status = withContext(Dispatchers.IO) { pull(context, api, ward) }
                    refresh++
                }
            }) { Text("Check now") }
        }
        if (status.isNotEmpty()) Text(status)
        val active = remember(refresh) { AlarmCenter.inbox(context).active(OffsetDateTime.now()) }
        if (active.isEmpty()) Text("No alerts held for this phone.")
        active.forEach { a ->
            val f = { k: String -> a[k]?.jsonPrimitive?.content ?: "" }
            Text("${if (f("is_test") != "false") "TEST · " else ""}${f("severity")} ${f("hazard")} · ward ${f("ward_id")} · #${f("sequence")} · until ${f("expires_at")}")
        }
    }
}

private fun permissionLine(context: Context, @Suppress("UNUSED_PARAMETER") refresh: Int): String {
    val nm = context.getSystemService(NotificationManager::class.java)
    val notes = if (Build.VERSION.SDK_INT >= 33) {
        ContextCompat.checkSelfPermission(context, Manifest.permission.POST_NOTIFICATIONS) == PackageManager.PERMISSION_GRANTED
    } else nm.areNotificationsEnabled()
    val full = Build.VERSION.SDK_INT < 34 || nm.canUseFullScreenIntent()
    val dnd = nm.isNotificationPolicyAccessGranted
    fun yn(b: Boolean) = if (b) "yes" else "NO"
    return "Notifications: ${yn(notes)} · full-screen alarm: ${yn(full)} · rings on silent: ${yn(dnd)}"
}

private fun firebaseToken(): String? = try {
    Tasks.await(FirebaseMessaging.getInstance().token, 20, TimeUnit.SECONDS)
} catch (e: Exception) { // IllegalStateException: no google-services.json in this build
    null
}

private fun register(api: String, ward: String): String {
    val token = firebaseToken()
        ?: return "Firebase is not set up in this build (NEEDS_FROM_ME item 6): use Check now to pull alerts."
    val body = buildJsonObject {
        put("token", token)
        putJsonArray("wards") { add(JsonPrimitive(ward)) }
        put("lang", "en")
        put("consent", true)
        put("test", true)
    }
    return runCatching {
        val (code, text) = http("$api/v1/devices/register", body.toString())
        if (code == 200) "Registered for ward $ward (TEST alerts)." else "Refused ($code): $text"
    }.getOrElse { "Could not reach the server: ${it.message}" }
}

/** Alerts in force for the ward, each through AlarmCenter (signature checked there). */
private fun pull(context: Context, api: String, ward: String): String = runCatching {
    val (code, text) = http("$api/v1/alerts?ward_id=${URLEncoder.encode(ward, "UTF-8")}")
    if (code != 200) return "Server said $code: $text"
    val alerts = Json.parseToJsonElement(text).jsonObject["alerts"]?.jsonArray ?: return "No alerts list in the answer."
    if (alerts.isEmpty()) return "No alerts in force for ward $ward."
    AlarmCenter.channels(context)
    val results = alerts.map { a ->
        val alert = a.jsonObject
        val id = alert["alert_id"]?.jsonPrimitive?.content ?: ""
        val shown = runCatching { wording(api, id, alert["sequence"]?.jsonPrimitive?.content ?: "1") }.getOrNull()
        val d = AlarmCenter.handle(context, alert.toString(), shown, "pull")
        "${d.verdict.reason}${d.action?.let { " → $it" } ?: ""}"
    }
    "${alerts.size} alert(s): ${results.joinToString("; ")}"
}.getOrElse { "Could not reach the server: ${it.message}" }

private fun wording(api: String, id: String, sequence: String): String {
    val (code, text) = http("$api/v1/alerts/${URLEncoder.encode(id, "UTF-8")}/text?lang=en&sequence=$sequence")
    if (code != 200) error("no wording")
    val t = Json.parseToJsonElement(text).jsonObject
    fun f(k: String) = t[k]?.jsonPrimitive?.content ?: ""
    val notes = t["notes"]?.jsonArray?.map { it.jsonPrimitive.content } ?: emptyList()
    val test = if (notes.any { it.contains("TEST") }) "TEST · " else ""
    return buildJsonObject {
        put("title", "$test${f("level_label")} · ${f("place")}")
        put("body", listOf(f("until"), f("instruction")).filter { it.isNotBlank() && it != "null" }.joinToString(". "))
        put("lang", "en")
    }.toString()
}

private fun http(url: String, post: String? = null): Pair<Int, String> {
    val conn = URL(url).openConnection() as HttpURLConnection
    conn.connectTimeout = 10_000
    conn.readTimeout = 30_000
    if (post != null) {
        conn.requestMethod = "POST"
        conn.doOutput = true
        conn.setRequestProperty("Content-Type", "application/json")
        conn.outputStream.use { it.write(post.toByteArray()) }
    }
    val code = conn.responseCode
    val text = (if (code < 400) conn.inputStream else conn.errorStream)?.use { it.readBytes().toString(Charsets.UTF_8) } ?: ""
    return code to text
}
