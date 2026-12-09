package org.hazardlens.gateway

import android.content.Context
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.jsonObject
import org.hazardlens.core.Gateway
import java.io.File
import java.net.HttpURLConnection
import java.net.URI

/** Signed calls to the SMS bridge on the PC. The key never leaves app-private storage. */
class Bridge(private val base: String, private val key: ByteArray) {

    fun call(method: String, path: String, body: String = ""): JsonObject {
        val bytes = body.toByteArray(Charsets.UTF_8)
        val time = System.currentTimeMillis() / 1000
        val conn = URI(base.trimEnd('/') + path).toURL().openConnection() as HttpURLConnection
        conn.requestMethod = method
        conn.connectTimeout = 5000
        conn.readTimeout = 10000
        conn.setRequestProperty(Gateway.TIME_HEADER, time.toString())
        conn.setRequestProperty(Gateway.SIGN_HEADER, Gateway.sign(key, method, path, time, bytes))
        if (method == "POST") {
            conn.doOutput = true
            conn.setRequestProperty("Content-Type", "application/json")
            conn.outputStream.use { it.write(bytes) }
        }
        try {
            val code = conn.responseCode
            val text = (if (code < 400) conn.inputStream else conn.errorStream)
                ?.bufferedReader(Charsets.UTF_8)?.use { it.readText() } ?: ""
            if (code >= 400) throw BridgeError(code, text.take(200))
            return Json.parseToJsonElement(text.ifBlank { "{}" }).jsonObject
        } finally {
            conn.disconnect()
        }
    }

    class BridgeError(val code: Int, detail: String) : Exception("bridge $code: $detail")

    companion object {
        const val DEFAULT_URL = "http://127.0.0.1:8030"
        private const val PREFS = "gateway"

        fun keyFile(context: Context) = File(context.filesDir, "gateway.key")

        /** The bridge, or null while the phone is not paired (no key file yet). */
        fun from(context: Context): Bridge? {
            val file = keyFile(context)
            if (!file.exists()) return null
            val key = runCatching { Gateway.keyFromHex(file.readText()) }.getOrNull() ?: return null
            return Bridge(url(context), key)
        }

        fun url(context: Context): String =
            context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).getString("bridge", null) ?: DEFAULT_URL

        fun setUrl(context: Context, url: String) {
            context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit().putString("bridge", url).apply()
        }
    }
}
