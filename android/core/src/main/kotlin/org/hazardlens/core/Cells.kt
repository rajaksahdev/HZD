package org.hazardlens.core

import com.uber.h3core.H3Core

/**
 * Stage 38: the phone works out its own res-8 H3 cell from its position, on the phone. The cell
 * is used only there (to look up its wards in the signed route pack and to filter the region's
 * alerts); it is never sent anywhere. h3-java wraps the same C library as Python's h3, and the
 * vectors check that both give the same cell for the same point.
 */
object Cells {
    const val RES = 8

    /** On Android the C library comes from the APK's jniLibs (System.loadLibrary), not from a
     * copy unpacked out of the jar; the app sets this before the first use. */
    @Volatile var systemLibrary = false
    private val h3: H3Core by lazy { if (systemLibrary) H3Core.newSystemInstance() else H3Core.newInstance() }

    fun at(lat: Double, lon: Double): String = h3.latLngToCellAddress(lat, lon, RES)

    fun valid(cell: String): Boolean = runCatching { h3.isValidCell(cell) && h3.getResolution(cell) == RES }.getOrDefault(false)
}
