package org.hazardlens.core

import java.math.BigDecimal
import java.math.BigInteger
import java.math.MathContext
import java.math.RoundingMode
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive

/**
 * The bytes HazardLens signs, exactly as Python makes them (alerts/keys.py `canonical`):
 * `json.dumps(body without "signature", sort_keys=True, separators=(",", ":"), ensure_ascii=False)`.
 *
 * A phone re-serialises what it received and checks the signature over these bytes, so every
 * detail must match Python: key order by code point, Python's shortest float repr (1e-05, 1e+16,
 * 1.0, -0.0), integers of any size, and Python's string escapes. Cross-checked against
 * vectors.json, written by scripts/android_vectors.py.
 */
object Canonical {
    fun bytes(body: JsonObject): ByteArray =
        write(JsonObject(body.filterKeys { it != "signature" })).toByteArray(Charsets.UTF_8)

    fun write(e: JsonElement): String = StringBuilder().also { append(it, e) }.toString()

    private fun append(sb: StringBuilder, e: JsonElement) {
        when (e) {
            is JsonNull -> sb.append("null")
            is JsonObject -> {
                sb.append('{')
                e.keys.sorted().forEachIndexed { i, k ->
                    if (i > 0) sb.append(',')
                    string(sb, k)
                    sb.append(':')
                    append(sb, e.getValue(k))
                }
                sb.append('}')
            }
            is JsonArray -> {
                sb.append('[')
                e.forEachIndexed { i, x ->
                    if (i > 0) sb.append(',')
                    append(sb, x)
                }
                sb.append(']')
            }
            is JsonPrimitive -> when {
                e.isString -> string(sb, e.content)
                e.content == "true" || e.content == "false" -> sb.append(e.content)
                else -> sb.append(number(e.content))
            }
        }
    }

    /** A JSON number token as Python re-serialises it after json.loads. */
    fun number(token: String): String =
        if (token.any { it == '.' || it == 'e' || it == 'E' }) pyFloat(token.toDouble())
        else BigInteger(token).toString()

    /** Python's repr(float): the shortest digits that read back as the same double. */
    fun pyFloat(d: Double): String {
        require(d.isFinite()) { "JSON has no NaN or infinity" }
        if (d == 0.0) return if (1.0 / d < 0) "-0.0" else "0.0"
        val exact = BigDecimal(d)
        var short = exact
        for (p in 1..17) {
            val r = exact.round(MathContext(p, RoundingMode.HALF_EVEN))
            if (r.toDouble() == d) {
                short = r
                break
            }
        }
        short = short.stripTrailingZeros()
        val digits = short.unscaledValue().abs().toString()
        val decpt = digits.length - short.scale() // the decimal point sits after this many digits
        val sign = if (d < 0) "-" else ""
        val body = if (decpt > -4 && decpt <= 16) {
            when {
                decpt <= 0 -> "0." + "0".repeat(-decpt) + digits
                decpt >= digits.length -> digits + "0".repeat(decpt - digits.length) + ".0"
                else -> digits.substring(0, decpt) + "." + digits.substring(decpt)
            }
        } else {
            val exp = decpt - 1
            val mant = if (digits.length > 1) digits[0] + "." + digits.substring(1) else digits
            mant + "e" + (if (exp < 0) "-" else "+") + Math.abs(exp).toString().padStart(2, '0')
        }
        return sign + body
    }

    private fun string(sb: StringBuilder, s: String) {
        sb.append('"')
        for (c in s) {
            when (c) {
                '"' -> sb.append("\\\"")
                '\\' -> sb.append("\\\\")
                '\n' -> sb.append("\\n")
                '\r' -> sb.append("\\r")
                '\t' -> sb.append("\\t")
                '\b' -> sb.append("\\b")
                '\u000C' -> sb.append("\\f")
                else -> if (c < ' ') sb.append("\\u%04x".format(c.code)) else sb.append(c)
            }
        }
        sb.append('"')
    }
}
