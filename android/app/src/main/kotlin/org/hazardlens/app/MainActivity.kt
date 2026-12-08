package org.hazardlens.app

import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.FilterChip
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import java.io.File
import java.net.HttpURLConnection
import java.net.URL
import java.time.OffsetDateTime
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonPrimitive
import org.hazardlens.core.PackStore
import org.hazardlens.core.RoutePack

/**
 * Stage 36 skeleton: one screen (Stage 37 adds the alerts section and the alarm). Download a region's signed route pack, check it (core module,
 * the same rules as the server), keep it offline, and look up a cell's routes per hazard profile.
 * The TEST banner is part of every screen and cannot be turned off.
 */
class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val trusted = PackStore.trustedKeys(assets.open("pack_keys.json").bufferedReader().readText())
        val store = PackStore(File(filesDir, "packs"), trusted)
        val maps = PackStore(File(filesDir, "maps"), trusted, RoutePack.MAP_FORMAT) // Stage 39
        AlarmCenter.channels(this)
        org.hazardlens.core.Cells.systemLibrary = true // h3 from jniLibs (Stage 38)
        setContent { MaterialTheme { Surface(Modifier.fillMaxSize()) { Screen(store, maps) } } }
    }
}

@Composable
fun TestBanner() {
    Text(
        "TEST — not an official warning. Follow IMD, NDMA and local authorities.",
        color = Color.White,
        fontWeight = FontWeight.Bold,
        modifier = Modifier.fillMaxWidth().background(Color(0xFFB00020)).padding(12.dp),
    )
}

@Composable
fun Screen(store: PackStore, maps: PackStore) {
    var api by remember { mutableStateOf(BuildConfig.API_URL) }
    val saved = LocalContext.current.getSharedPreferences("hazardlens", android.content.Context.MODE_PRIVATE)
    var region by remember { mutableStateOf(saved.getString("region", "mumbai") ?: "mumbai") }
    var message by remember { mutableStateOf("") }
    var pack by remember { mutableStateOf<JsonObject?>(null) }
    var cell by remember { mutableStateOf(saved.getString("cell", "") ?: "") }
    var profile by remember { mutableStateOf(saved.getString("profile", "none") ?: "none") }
    val context = LocalContext.current
    val scope = rememberCoroutineScope()

    fun refresh() {
        pack = runCatching { store.held(region) }.getOrNull()
        val st = runCatching { store.status(region, OffsetDateTime.now()) }.getOrNull()
        message = when {
            pack == null -> "No pack held for $region."
            st?.ok == true -> "Holding pack ${pack!!["sequence"]} for $region, valid until ${pack!!["expires_at"]?.jsonPrimitive?.content}."
            else -> "Held pack for $region is not usable: ${st?.reason}."
        }
    }

    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState())) {
        TestBanner()
        Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            OutlinedTextField(api, { api = it }, label = { Text("API") }, modifier = Modifier.fillMaxWidth())
            OutlinedTextField(region, { region = it.trim() }, label = { Text("Region") }, modifier = Modifier.fillMaxWidth())
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                Button(onClick = {
                    scope.launch {
                        message = "Downloading…"
                        val verdict = withContext(Dispatchers.IO) {
                            runCatching {
                                val conn = URL("$api/v1/regions/$region/route-pack").openConnection() as HttpURLConnection
                                conn.connectTimeout = 10_000
                                conn.readTimeout = 60_000
                                val bytes = conn.inputStream.use { it.readBytes() }
                                store.offer(region, bytes, OffsetDateTime.now())
                            }
                        }
                        verdict.onSuccess { v ->
                            refresh()
                            if (!v.ok) message = "Refused new pack (${v.reason}); kept what was held. $message"
                        }.onFailure { message = "Download failed: ${it.message}. Kept what was held." }
                    }
                }) { Text("Download pack") }
                Button(onClick = { refresh() }) { Text("Show held") }
            }
            // Stage 39: the signed street map for the region, and the escape map itself.
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                Button(onClick = {
                    scope.launch {
                        message = "Downloading the street map…"
                        message = withContext(Dispatchers.IO) {
                            runCatching {
                                val conn = URL("$api/v1/regions/$region/map-pack").openConnection() as HttpURLConnection
                                conn.connectTimeout = 10_000
                                conn.readTimeout = 120_000
                                val v = maps.offer(region, conn.inputStream.use { it.readBytes() }, OffsetDateTime.now())
                                if (v.ok) "Street map ${maps.heldSequence(region)} for $region kept offline." else "Refused the map (${v.reason}); kept what was held."
                            }.getOrElse { "Map download failed: ${it.message}. Kept what was held." }
                        }
                    }
                }) { Text("Download map") }
                Button(onClick = {
                    saved.edit().putString("region", region).putString("cell", cell).putString("profile", profile).apply()
                    openEscape(context, profile, fromAlarm = false)
                }) { Text("Escape map") }
            }
            Text(message)
            AlertsSection(api, region, cell) { cell = it }
            pack?.let { p ->
                Text("${p["cells"]?.let { (it as JsonObject).size } ?: 0} cells, ${p["places"]?.jsonArray?.size ?: 0} places")
                OutlinedTextField(cell, { cell = it.trim() }, label = { Text("Cell (H3 res 8)") }, modifier = Modifier.fillMaxWidth())
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    p["profiles"]?.jsonArray?.map { it.jsonPrimitive.content }?.forEach { pr ->
                        FilterChip(selected = profile == pr, onClick = { profile = pr }, label = { Text(pr) })
                    }
                }
                val places = p["places"]?.jsonArray
                RoutePack.routes(p, cell, profile).forEach { r ->
                    val place = places?.getOrNull(r.place)?.jsonArray
                    val name = place?.getOrNull(1)?.jsonPrimitive?.content?.takeIf { it != "null" } ?: "(no name)"
                    val label = when (r.kind) {
                        "least_exposed" -> "Least exposed — NOT safe by the rule"
                        "hospital" -> "Safe hospital"
                        else -> "Safe shelter"
                    }
                    val pts = RoutePack.unroll(p, r.line).size
                    Text("$label: $name — ${r.km} km, about ${r.minutes} min on foot" +
                        (if (r.flaggedM > 0) ", ${r.flaggedM} m on hazardous road" else "") + " ($pts points)")
                }
            }
        }
    }
}
