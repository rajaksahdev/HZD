package org.hazardlens.core

import kotlin.math.abs
import kotlin.math.atan2
import kotlin.math.cos
import kotlin.math.hypot

/**
 * Following an escape route on the phone (Stage 39), exactly as relay/escape.py: where the person
 * is on the line, how far and how long is left, which way to walk, the next turn, and whether they
 * have left the line or arrived. Local metres around the route's first point. The position comes
 * from the phone's GPS and is never sent anywhere.
 */
object Escape {
    const val R = 6_371_008.8
    const val OFF_ROUTE_M = 40.0
    const val ARRIVED_M = 25.0
    const val AHEAD_M = 30.0
    const val TURN_DEG = 35.0

    data class Guidance(
        val alongM: Double, val leftM: Double, val totalM: Double, val offM: Double, val leftMin: Double,
        val bearing: Double, val nextTurnM: Double?, val turn: String?, val state: String,
    )

    fun toLocal(lat: Double, lon: Double, lat0: Double, lon0: Double): DoubleArray =
        doubleArrayOf(Math.toRadians(lon - lon0) * R * cos(Math.toRadians(lat0)), Math.toRadians(lat - lat0) * R)

    fun fromLocal(x: Double, y: Double, lat0: Double, lon0: Double): Pair<Double, Double> =
        Pair(lat0 + Math.toDegrees(y / R), lon0 + Math.toDegrees(x / (R * cos(Math.toRadians(lat0)))))

    private fun heading(a: DoubleArray, b: DoubleArray): Double = floorMod(Math.toDegrees(atan2(b[0] - a[0], b[1] - a[1])), 360.0)

    private fun turn(h1: Double, h2: Double): Double {
        val d = floorMod(h2 - h1, 360.0)
        return if (d > 180.0) d - 360.0 else d
    }

    /** Python's % on floats: the result has the sign of the divisor. */
    private fun floorMod(a: Double, b: Double): Double {
        val r = a % b
        return if (r != 0.0 && (r < 0) != (b < 0)) r + b else r
    }

    fun guide(line: List<Pair<Double, Double>>, lat: Double, lon: Double, walkMin: Double): Guidance {
        require(line.size >= 2) { "a route needs two points" }
        val (lat0, lon0) = line[0]
        val pts = line.map { toLocal(it.first, it.second, lat0, lon0) }
        val me = toLocal(lat, lon, lat0, lon0)
        val cum = DoubleArray(pts.size)
        for (i in 1 until pts.size) cum[i] = cum[i - 1] + hypot(pts[i][0] - pts[i - 1][0], pts[i][1] - pts[i - 1][1])
        val total = cum.last()

        var bestD = Double.POSITIVE_INFINITY
        var bestI = 0
        var bestT = 0.0
        for (i in 0 until pts.size - 1) {
            val ax = pts[i][0]; val ay = pts[i][1]
            val dx = pts[i + 1][0] - ax; val dy = pts[i + 1][1] - ay
            val len2 = dx * dx + dy * dy
            val t = if (len2 == 0.0) 0.0 else minOf(1.0, maxOf(0.0, ((me[0] - ax) * dx + (me[1] - ay) * dy) / len2))
            val d = hypot(ax + t * dx - me[0], ay + t * dy - me[1])
            if (d < bestD) { bestD = d; bestI = i; bestT = t }
        }
        val along = cum[bestI] + bestT * (cum[bestI + 1] - cum[bestI])
        val left = total - along

        val target = pointAt(pts, cum, minOf(total, along + AHEAD_M))
        val bearing = if (hypot(target[0] - me[0], target[1] - me[1]) < 1e-9) 0.0 else heading(me, target)

        var nextTurnM: Double? = null
        var turnSide: String? = null
        for (k in bestI + 1 until pts.size - 1) {
            if (cum[k] <= along || cum[k] == cum[k - 1] || cum[k + 1] == cum[k]) continue
            val change = turn(heading(pts[k - 1], pts[k]), heading(pts[k], pts[k + 1]))
            if (abs(change) >= TURN_DEG) {
                nextTurnM = cum[k] - along
                turnSide = if (change > 0) "right" else "left"
                break
            }
        }

        val endD = hypot(pts.last()[0] - me[0], pts.last()[1] - me[1])
        val state = when {
            endD <= ARRIVED_M -> "arrived"
            bestD > OFF_ROUTE_M -> "off_route"
            else -> "on_route"
        }
        return Guidance(along, left, total, bestD, if (total > 0) walkMin * left / total else 0.0, bearing, nextTurnM, turnSide, state)
    }

    fun pointAt(pts: List<DoubleArray>, cum: DoubleArray, s: Double): DoubleArray {
        if (s <= 0) return pts[0]
        for (i in 0 until pts.size - 1) {
            if (cum[i + 1] >= s) {
                val seg = cum[i + 1] - cum[i]
                val t = if (seg == 0.0) 0.0 else (s - cum[i]) / seg
                return doubleArrayOf(pts[i][0] + t * (pts[i + 1][0] - pts[i][0]), pts[i][1] + t * (pts[i + 1][1] - pts[i][1]))
            }
        }
        return pts.last()
    }
}
