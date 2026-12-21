package com.jms1717.eightmblocal.compression

import kotlin.math.sqrt

object AutoResolutionPlanner {
    private val ladder = listOf(2160, 1440, 1080, 720, 480, 360, 240)

    private fun codecMultiplier(codec: String?): Double {
        val value = codec.orEmpty().lowercase()
        return when {
            "av1" in value || "av01" in value -> 0.58
            "hevc" in value || "265" in value -> 0.72
            else -> 1.0
        }
    }

    /** Kotlin port of the desktop worker's auto-resolution heuristic (short-side, FPS, and codec aware). */
    fun chooseHeight(
        width: Int,
        height: Int,
        targetVideoKbps: Double,
        minHeight: Int = 240,
        fps: Double? = null,
        codec: String? = null,
    ): Int? {
        if (width <= 0 || height <= 0) return null
        val shortSide = minOf(width, height)
        if (targetVideoKbps <= 0) return minHeight.coerceAtMost(shortSide)
        val originalMegapixels = width * height / 1_000_000.0
        if (originalMegapixels <= 0) return null
        val effectiveFps = (fps?.takeIf { it > 0.0 } ?: 30.0).coerceIn(15.0, 120.0)
        val fpsScale = sqrt(effectiveFps / 30.0)
        val codecScale = codecMultiplier(codec)
        val minOk = 550.0 * fpsScale * codecScale
        val minFallback = 350.0 * fpsScale * codecScale
        val extremeFloor = 220.0 * fpsScale * codecScale
        val originalIndex = ladder.indexOfFirst { it <= shortSide }.let { if (it < 0) ladder.lastIndex else it }
        val density = targetVideoKbps / originalMegapixels
        val allowedDrop = when {
            density >= minOk * 1.15 -> 0
            density >= minOk -> 1
            density >= minFallback -> 2
            else -> ladder.size
        }
        fun densityAt(candidateShortSide: Int): Double {
            val scale = candidateShortSide.toDouble() / shortSide.toDouble()
            val megapixels = (width * scale) * (height * scale) / 1_000_000.0
            return if (megapixels > 0) targetVideoKbps / megapixels else 0.0
        }
        var chosen = ladder.firstOrNull { it <= shortSide && densityAt(it) >= minOk }
            ?: ladder.firstOrNull { it <= shortSide && densityAt(it) >= minFallback }
            ?: minHeight
        val recommendedIndex = ladder.indexOf(chosen).let { if (it < 0) originalIndex else it }
        val maximumDropIndex = (originalIndex + allowedDrop).coerceAtMost(ladder.lastIndex)
        chosen = ladder[minOf(recommendedIndex, maximumDropIndex)].coerceAtLeast(minHeight)
        if (shortSide >= 1440 && chosen < 1080 && densityAt(1080) >= minFallback) chosen = 1080
        if (shortSide >= 720 && chosen < 720 && densityAt(720) >= extremeFloor) chosen = 720
        return chosen.coerceAtMost(shortSide)
    }
}
