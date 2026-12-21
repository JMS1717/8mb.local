package com.jms1717.eightmblocal.compression

import kotlin.math.floor
import kotlin.math.min

object AutoAudioPlanner {
    private val allowedKbps = listOf(256, 192, 160, 128, 96, 64, 48, 32)
    private const val MAX_BUDGET_SHARE = 0.25
    private const val MIN_VIDEO_HEADROOM_KBPS = 100.0

    /** Mirrors the desktop v144 budget cap (<=25% of usable budget and >=100 kbps video headroom). */
    fun chooseKbps(targetMb: Double, durationMs: Long, preferredKbps: Int): Int {
        if (durationMs <= 0 || targetMb <= 0) return preferredKbps
        val usableKbps = targetMb * 8192.0 * (1.0 - SizePlanner.CONTAINER_OVERHEAD_RATIO) / (durationMs / 1000.0)
        val byShare = floor(usableKbps * MAX_BUDGET_SHARE).toInt()
        val byHeadroom = floor(usableKbps - MIN_VIDEO_HEADROOM_KBPS).toInt()
        val maximumAudio = min(byShare, byHeadroom).coerceAtLeast(32)
        if (preferredKbps <= maximumAudio) return preferredKbps
        return allowedKbps.firstOrNull { it <= maximumAudio && it <= preferredKbps } ?: 32
    }
}
