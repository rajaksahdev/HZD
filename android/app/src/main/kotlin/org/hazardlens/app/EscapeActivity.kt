package org.hazardlens.app

import android.Manifest
import android.annotation.SuppressLint
import android.content.Context
import android.content.pm.PackageManager
import android.hardware.Sensor
import android.hardware.SensorEvent
import android.hardware.SensorEventListener
import android.hardware.SensorManager
import android.location.Location
import android.location.LocationListener
import android.location.LocationManager
import android.os.Build
import android.os.Bundle
import android.view.WindowManager
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.gestures.detectTransformGestures
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.material3.Button
import androidx.compose.material3.FilterChip
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableDoubleStateOf
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.StrokeJoin
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.drawscope.rotate
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import java.io.File
import java.time.OffsetDateTime
import kotlin.math.roundToInt
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonPrimitive
import org.hazardlens.core.Cells
import org.hazardlens.core.Escape
import org.hazardlens.core.EscapeMap
import org.hazardlens.core.PackStore
import org.hazardlens.core.RoutePack

/**
 * Stage 39: the offline escape map (decided 2026-12-08: our own signed map file, "follow the
 * line"). It draws the held, checked base map (streets, water, area outlines) with the route of
 * the phone's cell for a hazard profile, and guides along it: a you-are-here dot from the phone's
 * GPS, an arrow toward the line ahead (turned by the compass), metres and minutes left, the next
 * turn, an off-route warning that offers the route from where the person now is, and arrival.
 * Everything runs offline; the position is never sent anywhere. Opened from the main screen and
 * from the alarm ("Show the way"), over the lock screen when it comes from the alarm.
 */
class EscapeActivity : ComponentActivity(), SensorEventListener, LocationListener {
    companion object {
        const val EXTRA_PROFILE = "profile"
        const val EXTRA_FROM_ALARM = "from_alarm"
        const val OSM = "Map © OpenStreetMap contributors (ODbL)"
    }

    private var position by mutableStateOf<Location?>(null)
    private var heading by mutableFloatStateOf(Float.NaN)

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        Cells.systemLibrary = true
        if (intent.getBooleanExtra(EXTRA_FROM_ALARM, false) && Build.VERSION.SDK_INT >= Build.VERSION_CODES.O_MR1) {
            setShowWhenLocked(true)
        }
        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        val prefs = getSharedPreferences("hazardlens", MODE_PRIVATE)
        val region = prefs.getString("region", "mumbai") ?: "mumbai"
        val trusted = PackStore.trustedKeys(assets.open("pack_keys.json").bufferedReader().readText())
        val now = OffsetDateTime.now()
        val routes = PackStore(File(filesDir, "packs"), trusted)
        val maps = PackStore(File(filesDir, "maps"), trusted, RoutePack.MAP_FORMAT)
        val pack = routes.held(region)?.takeIf { routes.status(region, now).ok }
        val mapOk = maps.status(region, now)
        setContent {
            MaterialTheme {
                EscapeScreen(region, pack, if (mapOk.ok) maps else null, mapOk.reason, prefs,
                    intent.getStringExtra(EXTRA_PROFILE) ?: prefs.getString("profile", "none") ?: "none")
            }
        }
    }

    @SuppressLint("MissingPermission") // checked just before
    override fun onResume() {
        super.onResume()
        val sm = getSystemService(SensorManager::class.java)
        sm?.getDefaultSensor(Sensor.TYPE_ROTATION_VECTOR)?.let { sm.registerListener(this, it, SensorManager.SENSOR_DELAY_UI) }
        if (checkSelfPermission(Manifest.permission.ACCESS_FINE_LOCATION) == PackageManager.PERMISSION_GRANTED ||
            checkSelfPermission(Manifest.permission.ACCESS_COARSE_LOCATION) == PackageManager.PERMISSION_GRANTED
        ) {
            val lm = getSystemService(LocationManager::class.java) ?: return
            for (p in listOf(LocationManager.GPS_PROVIDER, LocationManager.NETWORK_PROVIDER)) {
                if (!lm.isProviderEnabled(p)) continue
                lm.getLastKnownLocation(p)?.let { onLocationChanged(it) }
                lm.requestLocationUpdates(p, 2_000L, 3f, this)
            }
        }
    }

    override fun onPause() {
        super.onPause()
        getSystemService(SensorManager::class.java)?.unregisterListener(this)
        getSystemService(LocationManager::class.java)?.removeUpdates(this)
    }

    override fun onLocationChanged(location: Location) {
        val old = position
        // A fix replaces the held one if it is newer and not much worse, or clearly better.
        if (old == null || location.time - old.time > 10_000 || location.accuracy <= old.accuracy + 10) position = location
    }

    override fun onSensorChanged(event: SensorEvent) {
        val r = FloatArray(9)
        val o = FloatArray(3)
        SensorManager.getRotationMatrixFromVector(r, event.values)
        SensorManager.getOrientation(r, o)
        val rotation = (if (Build.VERSION.SDK_INT >= 30) display?.rotation else null) ?: 0
        val deg = ((Math.toDegrees(o[0].toDouble()) + rotation * 90.0 + 360.0) % 360.0).toFloat()
        if (heading.isNaN() || angleGap(deg, heading) > 2f) heading = deg
    }

    override fun onAccuracyChanged(sensor: Sensor?, accuracy: Int) = Unit

    private fun angleGap(a: Float, b: Float): Float {
        val d = ((a - b) % 360f + 360f) % 360f
        return if (d > 180f) 360f - d else d
    }

    @Composable
    private fun EscapeScreen(
        region: String, pack: JsonObject?, maps: PackStore?, mapReason: String,
        prefs: android.content.SharedPreferences, startProfile: String,
    ) {
        var map by remember { mutableStateOf<EscapeMap?>(null) }
        var loading by remember { mutableStateOf(maps != null) }
        var profile by remember { mutableStateOf(startProfile) }
        var cell by remember { mutableStateOf(prefs.getString("cell", "") ?: "") }
        LaunchedEffect(maps) {
            if (maps != null) {
                map = withContext(Dispatchers.Default) { runCatching { maps.held(region)?.let { EscapeMap.load(it) } }.getOrNull() }
                loading = false
            }
        }
        val pos = position
        if (cell.isBlank() && pos != null) cell = runCatching { Cells.at(pos.latitude, pos.longitude) }.getOrDefault("")
        val choice = pack?.let { p ->
            val rs = RoutePack.routes(p, cell, profile)
            (rs.firstOrNull { it.kind == "shelter" } ?: rs.firstOrNull())?.let { r -> r to RoutePack.unroll(p, r.line) }
        }
        val place = choice?.let { pack!!["places"]?.jsonArray?.getOrNull(it.first.place)?.jsonArray }
        val placeName = place?.getOrNull(1)?.jsonPrimitive?.content?.takeIf { it != "null" } ?: "(no name)"
        val guidance = if (choice != null && pos != null && choice.second.size >= 2) {
            Escape.guide(choice.second, pos.latitude, pos.longitude, choice.first.minutes.toDouble())
        } else null

        // The projection: the map's own origin, or the route's start when there is no map.
        val origin = map?.let { it.lat0 to it.lon0 } ?: choice?.second?.firstOrNull() ?: pos?.let { it.latitude to it.longitude }
        var cx by remember { mutableDoubleStateOf(Double.NaN) }
        var cy by remember { mutableDoubleStateOf(Double.NaN) }
        var mpp by remember { mutableDoubleStateOf(3.0) }
        var follow by remember { mutableStateOf(true) }
        fun xy(lat: Double, lon: Double) = Escape.toLocal(lat, lon, origin!!.first, origin.second)
        if (origin != null && (cx.isNaN() || follow)) {
            val c = pos?.let { xy(it.latitude, it.longitude) }
                ?: choice?.second?.let { it[it.size / 2] }?.let { xy(it.first, it.second) }
                ?: doubleArrayOf(0.0, 0.0)
            cx = c[0]; cy = c[1]
        }

        Column(Modifier.fillMaxSize()) {
            TestBanner()
            Column(Modifier.fillMaxWidth().background(Color(0xFF1B3A2B)).padding(12.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                val kind = when (choice?.first?.kind) {
                    "least_exposed" -> "Least exposed place — NOT safe by the rule"
                    "hospital" -> "Safe hospital"
                    null -> null
                    else -> "Safe shelter"
                }
                Text(
                    when {
                        pack == null -> "No checked route pack for $region: download it on the main screen."
                        choice == null && cell.isBlank() -> "Waiting for your position (or type your cell on the main screen)."
                        choice == null -> "No route for cell $cell and profile $profile."
                        else -> "$kind: $placeName"
                    },
                    color = Color.White, fontWeight = FontWeight.Bold, fontSize = 18.sp,
                )
                Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                    if (guidance != null && guidance.state != "arrived") Arrow(guidance.bearing, heading)
                    Text(guidanceText(guidance, choice?.first), color = Color.White, fontSize = 16.sp)
                }
                if (guidance?.state == "off_route" && pos != null) {
                    Button(onClick = {
                        cell = Cells.at(pos.latitude, pos.longitude)
                        prefs.edit().putString("cell", cell).apply()
                    }) { Text("Route from where I am now") }
                }
                Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                    (pack?.get("profiles")?.jsonArray?.map { it.jsonPrimitive.content } ?: emptyList()).forEach { pr ->
                        FilterChip(selected = profile == pr, onClick = { profile = pr; prefs.edit().putString("profile", pr).apply() },
                            label = { Text(pr, color = Color.White) })
                    }
                    OutlinedButton(onClick = { follow = true }) { Text(if (follow) "Following" else "Follow me", color = Color.White) }
                }
            }
            Box(Modifier.fillMaxSize()) {
                Canvas(
                    Modifier.fillMaxSize().background(Color(0xFFF4F1EA)).pointerInput(Unit) {
                        detectTransformGestures { _, pan, zoom, _ ->
                            follow = false
                            mpp = (mpp / zoom).coerceIn(0.5, 200.0)
                            cx -= pan.x * mpp
                            cy += pan.y * mpp
                        }
                    },
                ) {
                    if (origin == null || cx.isNaN()) return@Canvas
                    val view = EscapeMap.View(cx, cy, mpp, size.width.toInt(), size.height.toInt())
                    map?.scene(view)?.forEach { s ->
                        val (color, width) = LAYER_STYLE.getValue(s.layer)
                        val path = pathOf(s.xy)
                        if (s.layer == EscapeMap.Layer.MINOR) drawPath(path, Color(0xFFD9D3C7), style = Stroke(width + 3f, cap = StrokeCap.Round, join = StrokeJoin.Round))
                        drawPath(path, color, style = Stroke(width, cap = StrokeCap.Round, join = StrokeJoin.Round))
                    }
                    choice?.second?.let { line ->
                        val xs = FloatArray(line.size * 2)
                        line.forEachIndexed { j, (la, lo) -> val p = xy(la, lo); xs[2 * j] = view.sx(p[0]); xs[2 * j + 1] = view.sy(p[1]) }
                        drawPath(pathOf(xs), Color(0xFF1B7F3B), style = Stroke(14f, cap = StrokeCap.Round, join = StrokeJoin.Round))
                        val end = Offset(xs[xs.size - 2], xs[xs.size - 1])
                        drawCircle(Color(0xFF1B7F3B), 22f, end)
                        drawCircle(Color.White, 9f, end)
                    }
                    pos?.let {
                        val p = xy(it.latitude, it.longitude)
                        val c = Offset(view.sx(p[0]), view.sy(p[1]))
                        drawCircle(Color(0x331A73E8), (it.accuracy / mpp).toFloat().coerceAtLeast(12f), c)
                        drawCircle(Color.White, 16f, c)
                        drawCircle(Color(0xFF1A73E8), 11f, c)
                    }
                }
                Text(
                    when {
                        loading -> "Loading the map…"
                        map == null -> "No street map ($mapReason): download it on the main screen. The route still shows."
                        else -> OSM
                    },
                    fontSize = 11.sp,
                    modifier = Modifier.align(Alignment.BottomStart).background(Color(0xCCFFFFFF)).padding(4.dp),
                )
            }
        }
    }
}

private val LAYER_STYLE = mapOf(
    EscapeMap.Layer.AREA to (Color(0xFF9C7BB5) to 3f),
    EscapeMap.Layer.WATER to (Color(0xFF6FA8DC) to 3f),
    EscapeMap.Layer.PATH to (Color(0xFFB0A89A) to 2f),
    EscapeMap.Layer.MINOR to (Color.White to 5f),
    EscapeMap.Layer.MAJOR to (Color(0xFFF2C46D) to 9f),
)

private fun pathOf(xy: FloatArray): Path = Path().apply {
    moveTo(xy[0], xy[1])
    for (j in 1 until xy.size / 2) lineTo(xy[2 * j], xy[2 * j + 1])
}

private fun guidanceText(g: Escape.Guidance?, r: RoutePack.Route?): String {
    if (r == null) return ""
    if (g == null) return "${r.km} km, about ${r.minutes} min on foot. Waiting for your position."
    fun m(x: Double) = if (x >= 1000) "%.1f km".format(x / 1000) else "${x.roundToInt()} m"
    return when (g.state) {
        "arrived" -> "You have arrived. Follow the instructions of local authorities."
        "off_route" -> "You are ${m(g.offM)} from the route. Walk back toward the arrow, or route from here."
        else -> "${m(g.leftM)} left, about ${g.leftMin.roundToInt()} min" +
            (g.nextTurnM?.let { "\nTurn ${g.turn} in ${m(it)}" } ?: "\nStraight on to the end")
    }
}

/** An arrow toward the line ahead: turned by the compass when there is one, else north-up. */
@Composable
private fun Arrow(bearing: Double, heading: Float) {
    val angle = if (heading.isNaN()) bearing.toFloat() else (bearing.toFloat() - heading)
    Canvas(Modifier.size(56.dp).background(Color.White, shape = androidx.compose.foundation.shape.CircleShape)) {
        rotate(angle) {
            val w = size.width
            val p = Path().apply {
                moveTo(w / 2, w * 0.12f); lineTo(w * 0.78f, w * 0.82f); lineTo(w / 2, w * 0.66f); lineTo(w * 0.22f, w * 0.82f); close()
            }
            drawPath(p, Color(0xFF1B7F3B))
        }
    }
}

/** Open the escape map (from the main screen or the alarm). */
fun openEscape(context: Context, profile: String?, fromAlarm: Boolean) {
    context.startActivity(
        android.content.Intent(context, EscapeActivity::class.java).apply {
            profile?.let { putExtra(EscapeActivity.EXTRA_PROFILE, it) }
            putExtra(EscapeActivity.EXTRA_FROM_ALARM, fromAlarm)
            if (context !is android.app.Activity) addFlags(android.content.Intent.FLAG_ACTIVITY_NEW_TASK)
        },
    )
}
