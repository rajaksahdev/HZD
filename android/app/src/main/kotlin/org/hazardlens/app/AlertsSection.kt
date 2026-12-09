package org.hazardlens.app

import android.Manifest
import android.annotation.SuppressLint
import android.app.NotificationManager
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.location.Location
import android.location.LocationManager
import android.net.Uri
import android.os.Build
import android.provider.Settings
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.Checkbox
import androidx.compose.material3.OutlinedTextField
import androidx.compose.ui.Alignment
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.foundation.layout.Row
import androidx.compose.material3.Button
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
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
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.put
import org.hazardlens.core.Cells

/**
 * Stages 37-38 (and 40: check-ins, safe / need help) on the main screen. What the alarm needs (permissions); where this phone is, as an
 * H3 cell worked out on the phone and its wards from the signed route pack (never sent
 * anywhere); subscribing to the region's alerts (a Firebase topic: the server learns nothing,
 * Firebase only the region); pulling the region's alerts in force (the same checked path); and
 * the alerts the phone shows.
 */
@Composable
fun AlertsSection(api: String, region: String, cell: String, onCell: (String) -> Unit) {
    val context = LocalContext.current
    val prefs = remember { context.getSharedPreferences("hazardlens", Context.MODE_PRIVATE) }
    var status by remember { mutableStateOf("") }
    var refresh by remember { mutableIntStateOf(0) }
    val scope = rememberCoroutineScope()
    val askNotifications = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { refresh++ }
    val askLocation = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { granted ->
        if (!granted) {
            status = "No location permission: type your cell instead."
        } else {
            scope.launch {
                status = "Finding your place on this phone…"
                status = withContext(Dispatchers.IO) { locate(context) }?.let { (c, acc) ->
                    onCell(c)
                    "Your cell is $c (±${acc.toInt()} m). It stays on this phone."
                } ?: "No position yet: try outdoors, or type your cell."
            }
        }
    }

    // The alarm screen and the filter read the saved region and cell.
    prefs.edit().putString("region", region).putString("cell", cell).apply()
    val areas = remember(region, cell, refresh) { AlarmCenter.myAreas(context) }

    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Text("Alerts (TEST)", fontWeight = FontWeight.Bold)
        Text(permissionLine(context, refresh))
        FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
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
        Text(
            when {
                areas == null -> "Place unknown (no cell, or no checked pack with a ward map): every alert for $region counts."
                areas.isEmpty() -> "Cell $cell is in no ward of $region: its alerts are shown as elsewhere."
                else -> "Cell $cell is in ward(s) ${areas.sorted().joinToString(", ")}: only their alerts ring or notify."
            },
        )
        // Stage 40: these wrap onto a second line on narrow phones instead of squeezing "Check now".
        FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
            OutlinedButton(onClick = { askLocation.launch(Manifest.permission.ACCESS_FINE_LOCATION) }) { Text("Use my location") }
            Button(onClick = {
                scope.launch {
                    status = "Subscribing…"
                    status = withContext(Dispatchers.IO) { subscribe(region) }
                }
            }) { Text("Subscribe") }
            Button(onClick = {
                scope.launch {
                    status = "Checking…"
                    status = withContext(Dispatchers.IO) { pull(context, api) }
                    refresh++
                }
            }) { Text("Check now") }
        }
        if (status.isNotEmpty()) Text(status)
        val active = remember(refresh) { AlarmCenter.inbox(context).active(OffsetDateTime.now()) }
        if (active.isEmpty()) Text("No alerts shown on this phone.")
        val device = remember(refresh) { CheckIn.device(context) }
        active.forEach { a ->
            val f = { k: String -> a[k]?.jsonPrimitive?.content ?: "" }
            Text("${if (f("is_test") != "false") "TEST · " else ""}${f("severity")} ${f("hazard")} · ward ${f("ward_id")} · #${f("sequence")} · until ${f("expires_at")}")
            if (device != null && f("message_type") != "cancel") {
                FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    OutlinedButton(onClick = {
                        scope.launch { status = withContext(Dispatchers.IO) { CheckIn.answer(context, f("alert_id"), "safe") } }
                    }) { Text("I am safe") }
                    Button(onClick = {
                        scope.launch { status = withContext(Dispatchers.IO) { CheckIn.answer(context, f("alert_id"), "help") } }
                    }) { Text("I need help") }
                }
            }
        }
        CheckInBox(api, areas, device, onChange = { status = it; refresh++ })
    }
}

/**
 * Stage 40: opt-in check-ins. Off until the owner ticks the consent box; the optional number gets
 * a TEST text only if this phone misses an alert, and is kept sealed on the server.
 */
@Composable
private fun CheckInBox(api: String, areas: Set<String>?, device: CheckIn.Device?, onChange: (String) -> Unit) {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    var consent by remember { mutableStateOf(false) }
    var number by remember { mutableStateOf("") }
    Text("Check-ins after an alert (optional, TEST)", fontWeight = FontWeight.Bold)
    if (device != null) {
        Text("Checked in for ward(s) ${device.wards.joinToString(", ")}." + (device.sms?.let { " Backup SMS to $it." } ?: " No backup SMS."))
        OutlinedButton(onClick = {
            scope.launch { onChange(withContext(Dispatchers.IO) { CheckIn.unregister(context) }) }
        }) { Text("Stop check-ins") }
        return
    }
    Text(
        "This phone tells the server it got each alert for your ward(s), so you can answer 'safe' or " +
            "'need help'. Your place is sent only with 'need help'. The number below is optional: it gets " +
            "a TEST text if this phone misses an alert.",
    )
    if (areas.isNullOrEmpty()) {
        Text("Save your cell first (Use my location): check-ins need your ward.")
        return
    }
    Row(verticalAlignment = Alignment.CenterVertically) {
        Checkbox(checked = consent, onCheckedChange = { consent = it })
        Text("I agree to check-ins for ward(s) ${areas.sorted().joinToString(", ")}")
    }
    OutlinedTextField(
        value = number, onValueChange = { number = it.take(16) },
        label = { Text("Backup mobile number (optional)") },
        keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Phone),
        singleLine = true,
    )
    Button(enabled = consent, onClick = {
        scope.launch {
            val lang = context.getSharedPreferences("hazardlens", Context.MODE_PRIVATE).getString("lang", "en") ?: "en"
            onChange(withContext(Dispatchers.IO) { CheckIn.register(context, api, areas, lang, number.ifBlank { null }) })
        }
    }) { Text("Check in") }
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

/** The phone's position, turned into its res-8 cell here; nothing is sent. (cell, accuracy m). */
@SuppressLint("MissingPermission") // asked for just before
private fun locate(context: Context): Pair<String, Float>? {
    val lm = context.getSystemService(LocationManager::class.java) ?: return null
    val providers = listOf(LocationManager.GPS_PROVIDER, LocationManager.NETWORK_PROVIDER).filter { lm.isProviderEnabled(it) }
    var best: Location? = providers.mapNotNull { runCatching { lm.getLastKnownLocation(it) }.getOrNull() }
        .filter { System.currentTimeMillis() - it.time < 10 * 60 * 1000 }
        .minByOrNull { it.accuracy }
    if (best == null && Build.VERSION.SDK_INT >= 30 && providers.isNotEmpty()) {
        val done = CountDownLatch(1)
        lm.getCurrentLocation(providers.first(), null, context.mainExecutor) { best = it; done.countDown() }
        done.await(30, TimeUnit.SECONDS)
    }
    val loc = best ?: return null
    val cell = runCatching { Cells.at(loc.latitude, loc.longitude) }.getOrNull() ?: return null
    return cell to loc.accuracy
}

/** Region broadcast (Stage 38): the phone joins its region's TEST topic itself. */
private fun subscribe(region: String): String {
    val topic = "hz-$region-test" // delivery/channels.py topic_for; live alerts would be hz-$region
    return try {
        Tasks.await(FirebaseMessaging.getInstance().subscribeToTopic(topic), 20, TimeUnit.SECONDS)
        "Subscribed to $region's TEST alerts. The server keeps nothing about this phone."
    } catch (e: IllegalStateException) {
        "Firebase is not set up in this build (NEEDS_FROM_ME item 6): use Check now to pull alerts."
    } catch (e: Exception) {
        "Could not subscribe: ${e.message}"
    }
}

/** Every alert in force (the whole region: the server is not told the ward), each through
 * AlarmCenter, which checks it and filters by this phone's own wards. */
private fun pull(context: Context, api: String): String = runCatching {
    val (code, text) = http("$api/v1/alerts")
    if (code != 200) return "Server said $code: $text"
    val alerts = Json.parseToJsonElement(text).jsonObject["alerts"]?.jsonArray ?: return "No alerts list in the answer."
    if (alerts.isEmpty()) return "No alerts in force."
    AlarmCenter.channels(context)
    val results = alerts.map { a ->
        val alert = a.jsonObject
        val id = alert["alert_id"]?.jsonPrimitive?.content ?: ""
        val lang = context.getSharedPreferences("hazardlens", Context.MODE_PRIVATE).getString("lang", "en") ?: "en"
        val shown = runCatching { wording(api, id, alert["sequence"]?.jsonPrimitive?.content ?: "1", lang) }.getOrNull()
        val d = AlarmCenter.handle(context, alert.toString(), shown, "pull")
        "${alert["ward_id"]?.jsonPrimitive?.content}: ${d.verdict.reason}${d.action?.let { " → $it" } ?: ""}"
    }
    "${alerts.size} alert(s): ${results.joinToString("; ")}"
}.getOrElse { "Could not reach the server: ${it.message}" }

private fun wording(api: String, id: String, sequence: String, lang: String): String {
    val (code, text) = http("$api/v1/alerts/${URLEncoder.encode(id, "UTF-8")}/text?lang=$lang&sequence=$sequence")
    if (code != 200) error("no wording")
    val t = Json.parseToJsonElement(text).jsonObject
    fun f(k: String) = t[k]?.jsonPrimitive?.content ?: ""
    val notes = t["notes"]?.jsonArray?.map { it.jsonPrimitive.content } ?: emptyList()
    val test = if (notes.any { it.contains("TEST") }) "TEST · " else ""
    return buildJsonObject {
        put("title", "$test${f("level_label")} · ${f("place")}")
        put("body", listOf(f("until"), f("instruction")).filter { it.isNotBlank() && it != "null" }.joinToString(". "))
        put("lang", f("language"))
    }.toString()
}

private fun http(url: String): Pair<Int, String> {
    val conn = URL(url).openConnection() as HttpURLConnection
    conn.connectTimeout = 10_000
    conn.readTimeout = 30_000
    val code = conn.responseCode
    val text = (if (code < 400) conn.inputStream else conn.errorStream)?.use { it.readBytes().toString(Charsets.UTF_8) } ?: ""
    return code to text
}
