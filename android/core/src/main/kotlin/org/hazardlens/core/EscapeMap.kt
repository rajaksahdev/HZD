package org.hazardlens.core

import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.double

/**
 * Stage 39: the offline base map (models/map_pack.py), loaded once into flat float arrays in local
 * metres around the map's centre, and turned into screen strokes for a view. The app draws the
 * strokes on a Compose Canvas; the core's tests draw the same strokes into PNG files, so the map
 * can be looked at without a phone. Load only a map that passed RoutePack.check with MAP_FORMAT.
 *
 * Memory: Nepal, the largest map, is about 1.2 million road points (about 10 MB of floats).
 */
class EscapeMap private constructor(
    val region: String,
    val lat0: Double,
    val lon0: Double,
    private val lines: Map<Layer, List<FloatArray>>,
    private val boxes: Map<Layer, FloatArray>, // per line: minX, minY, maxX, maxY
    val areaNames: List<Pair<String, String>>,
) {
    /** Bottom to top. */
    enum class Layer { AREA, WATER, PATH, MINOR, MAJOR }

    /** A view: centre in local metres, metres per pixel, size in pixels. */
    data class View(val cx: Double, val cy: Double, val metresPerPx: Double, val width: Int, val height: Int) {
        fun sx(x: Double) = ((x - cx) / metresPerPx + width / 2.0).toFloat()
        fun sy(y: Double) = (height / 2.0 - (y - cy) / metresPerPx).toFloat()
    }

    data class Stroke(val layer: Layer, val xy: FloatArray)

    fun count(layer: Layer) = lines[layer]?.size ?: 0
    fun points(layer: Layer) = lines[layer]?.sumOf { it.size / 2 } ?: 0

    fun local(lat: Double, lon: Double): DoubleArray = Escape.toLocal(lat, lon, lat0, lon0)

    /** Which layers a zoom shows: paths up close, minor roads from street level, the rest always. */
    fun visible(layer: Layer, metresPerPx: Double) = when (layer) {
        Layer.PATH -> metresPerPx <= 4.0
        Layer.MINOR -> metresPerPx <= 12.0
        else -> true
    }

    /** The strokes inside a view, bottom layer first, in screen pixels. */
    fun scene(view: View): List<Stroke> {
        val halfW = view.width / 2.0 * view.metresPerPx
        val halfH = view.height / 2.0 * view.metresPerPx
        val minX = view.cx - halfW; val maxX = view.cx + halfW
        val minY = view.cy - halfH; val maxY = view.cy + halfH
        val out = ArrayList<Stroke>()
        for (layer in Layer.entries) {
            if (!visible(layer, view.metresPerPx)) continue
            val ls = lines[layer] ?: continue
            val bx = boxes.getValue(layer)
            for (i in ls.indices) {
                if (bx[4 * i + 2] < minX || bx[4 * i] > maxX || bx[4 * i + 3] < minY || bx[4 * i + 1] > maxY) continue
                val src = ls[i]
                val xy = FloatArray(src.size)
                for (j in 0 until src.size / 2) {
                    xy[2 * j] = view.sx(src[2 * j].toDouble())
                    xy[2 * j + 1] = view.sy(src[2 * j + 1].toDouble())
                }
                out.add(Stroke(layer, xy))
            }
        }
        return out
    }

    /** A route or any lat/lon line in screen pixels for a view. */
    fun project(view: View, line: List<Pair<Double, Double>>): FloatArray {
        val xy = FloatArray(line.size * 2)
        line.forEachIndexed { j, (lat, lon) ->
            val p = local(lat, lon)
            xy[2 * j] = view.sx(p[0]); xy[2 * j + 1] = view.sy(p[1])
        }
        return xy
    }

    companion object {
        fun load(map: JsonObject): EscapeMap {
            val bbox = map.getValue("bbox").jsonArray.map { it.jsonPrimitive.double }
            val lat0 = (bbox[1] + bbox[3]) / 2
            val lon0 = (bbox[0] + bbox[2]) / 2
            val raw = linkedMapOf<Layer, List<String>>()
            val roads = map.getValue("roads") as JsonObject
            raw[Layer.MAJOR] = roads["major"]?.jsonArray?.map { it.jsonPrimitive.content } ?: emptyList()
            raw[Layer.MINOR] = roads["minor"]?.jsonArray?.map { it.jsonPrimitive.content } ?: emptyList()
            raw[Layer.PATH] = roads["path"]?.jsonArray?.map { it.jsonPrimitive.content } ?: emptyList()
            raw[Layer.WATER] = map["water"]?.jsonArray?.map { it.jsonPrimitive.content } ?: emptyList()
            val names = ArrayList<Pair<String, String>>()
            val areaLines = ArrayList<String>()
            map["areas"]?.jsonArray?.forEach { a ->
                val arr = a.jsonArray
                names.add(arr[0].jsonPrimitive.content to arr[1].jsonPrimitive.content)
                arr[2].jsonArray.forEach { areaLines.add(it.jsonPrimitive.content) }
            }
            raw[Layer.AREA] = areaLines
            val lines = HashMap<Layer, List<FloatArray>>()
            val boxes = HashMap<Layer, FloatArray>()
            for ((layer, encs) in raw) {
                val arrs = ArrayList<FloatArray>(encs.size)
                val bx = FloatArray(encs.size * 4)
                encs.forEachIndexed { i, enc ->
                    val pts = Polyline.decode(enc)
                    val xy = FloatArray(pts.size * 2)
                    var x0 = Float.MAX_VALUE; var y0 = Float.MAX_VALUE; var x1 = -Float.MAX_VALUE; var y1 = -Float.MAX_VALUE
                    pts.forEachIndexed { j, (lat, lon) ->
                        val p = Escape.toLocal(lat, lon, lat0, lon0)
                        val x = p[0].toFloat(); val y = p[1].toFloat()
                        xy[2 * j] = x; xy[2 * j + 1] = y
                        if (x < x0) x0 = x; if (y < y0) y0 = y; if (x > x1) x1 = x; if (y > y1) y1 = y
                    }
                    arrs.add(xy)
                    bx[4 * i] = x0; bx[4 * i + 1] = y0; bx[4 * i + 2] = x1; bx[4 * i + 3] = y1
                }
                lines[layer] = arrs
                boxes[layer] = bx
            }
            return EscapeMap(map.getValue("region").jsonPrimitive.content, lat0, lon0, lines, boxes, names)
        }
    }
}
