package org.hazardlens.gateway

import java.time.LocalTime
import java.time.format.DateTimeFormatter

/** The last lines the status screen shows. Numbers are never logged, only text ids. */
object Log {
    private val lines = ArrayDeque<String>()
    private val fmt = DateTimeFormatter.ofPattern("HH:mm:ss")

    @Synchronized
    fun add(line: String) {
        lines.addFirst("${LocalTime.now().format(fmt)}  $line")
        while (lines.size > 40) lines.removeLast()
    }

    @Synchronized
    fun text(): String = lines.joinToString("\n")
}
