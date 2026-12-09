package org.hazardlens.gateway

import android.Manifest
import android.app.Activity
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.widget.Button
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import kotlin.concurrent.thread

/**
 * Status and switches. `python -m delivery.gateway --pair SERIAL` writes the key and opens this
 * screen with the bridge address (extra "bridge"). Nothing here shows the key or any number.
 */
class MainActivity : Activity() {
    private lateinit var status: TextView
    private lateinit var log: TextView
    private val ui = Handler(Looper.getMainLooper())
    private val tick = object : Runnable {
        override fun run() {
            refresh()
            ui.postDelayed(this, 3000)
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        intent.getStringExtra("bridge")?.let { Bridge.setUrl(this, it) }
        val pad = (16 * resources.displayMetrics.density).toInt()
        status = TextView(this).apply { textSize = 16f }
        log = TextView(this).apply { textSize = 12f; typeface = android.graphics.Typeface.MONOSPACE }
        val banner = TextView(this).apply {
            text = "TEST: texts from this phone are TEST messages of a student prototype."
            setBackgroundColor(0xFFFFE08A.toInt())
            setPadding(pad, pad / 2, pad, pad / 2)
        }
        val start = Button(this).apply { text = "Start gateway"; setOnClickListener { startGateway() } }
        val stop = Button(this).apply {
            text = "Stop"
            setOnClickListener { startService(Intent(this@MainActivity, GatewayService::class.java).setAction(GatewayService.STOP)) }
        }
        val ping = Button(this).apply { text = "Check bridge"; setOnClickListener { ping() } }
        val col = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(pad, pad, pad, pad)
            addView(banner); addView(status); addView(start); addView(stop); addView(ping); addView(log)
        }
        setContentView(ScrollView(this).apply { addView(col) })
        askPermissions()
    }

    override fun onResume() {
        super.onResume()
        ui.post(tick)
    }

    override fun onPause() {
        ui.removeCallbacks(tick)
        super.onPause()
    }

    private fun needed() = buildList {
        add(Manifest.permission.SEND_SMS)
        add(Manifest.permission.RECEIVE_SMS)
        if (Build.VERSION.SDK_INT >= 33) add(Manifest.permission.POST_NOTIFICATIONS)
    }

    private fun missing() = needed().filter { checkSelfPermission(it) != PackageManager.PERMISSION_GRANTED }

    private fun askPermissions() {
        val m = missing()
        if (m.isNotEmpty()) requestPermissions(m.toTypedArray(), 1)
    }

    private fun startGateway() {
        if (missing().isNotEmpty()) {
            askPermissions()
            return
        }
        startForegroundService(Intent(this, GatewayService::class.java))
    }

    private fun ping() {
        thread {
            val line = try {
                val b = Bridge.from(this) ?: throw IllegalStateException("not paired: no key")
                val out = b.call("GET", "/gateway/ping")
                "bridge ok, ${out["queued"]} queued"
            } catch (e: Exception) {
                "bridge: ${e.message}"
            }
            Log.add(line)
        }
    }

    private fun refresh() {
        val paired = Bridge.keyFile(this).exists()
        status.text = buildString {
            appendLine(if (paired) "Paired (key on this phone)" else "Not paired: run python -m delivery.gateway --pair <serial>")
            appendLine("Bridge: ${Bridge.url(this@MainActivity)}")
            appendLine("Texts sent today: ${GatewayService.sentToday(this@MainActivity)} of ${GatewayService.PHONE_CAP}")
            if (missing().isNotEmpty()) appendLine("Missing permission: ${missing().joinToString { it.substringAfterLast('.') }}")
        }
        log.text = Log.text()
    }
}
