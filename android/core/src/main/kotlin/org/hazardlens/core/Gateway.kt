package org.hazardlens.core

import java.security.MessageDigest
import javax.crypto.Mac
import javax.crypto.spec.SecretKeySpec

/**
 * Stage 40: how the gateway phone signs its requests to the SMS bridge, exactly as
 * delivery/gateway.py does: hex HMAC-SHA256(key, METHOD \n PATH \n TIME \n hex SHA-256(body)),
 * sent as X-HZ-Time and X-HZ-Sign. Tested on the vectors scripts/android_vectors.py writes.
 */
object Gateway {
    const val WINDOW_SECONDS = 300L
    const val TIME_HEADER = "X-HZ-Time"
    const val SIGN_HEADER = "X-HZ-Sign"

    private fun hex(bytes: ByteArray) = bytes.joinToString("") { "%02x".format(it) }

    fun stringToSign(method: String, path: String, time: Long, body: ByteArray): String =
        "${method.uppercase()}\n$path\n$time\n${hex(MessageDigest.getInstance("SHA-256").digest(body))}"

    fun sign(key: ByteArray, method: String, path: String, time: Long, body: ByteArray): String {
        val mac = Mac.getInstance("HmacSHA256")
        mac.init(SecretKeySpec(key, "HmacSHA256"))
        return hex(mac.doFinal(stringToSign(method, path, time, body).toByteArray(Charsets.UTF_8)))
    }

    fun keyFromHex(text: String): ByteArray {
        val clean = text.trim()
        require(clean.length == 64 && clean.all { it in "0123456789abcdefABCDEF" }) { "a 32-byte hex key" }
        return ByteArray(32) { clean.substring(it * 2, it * 2 + 2).toInt(16).toByte() }
    }
}
