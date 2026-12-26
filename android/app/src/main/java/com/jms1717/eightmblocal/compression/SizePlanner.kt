package com.jms1717.eightmblocal.compression

import java.util.Locale
import kotlin.math.abs
import kotlin.math.floor
import kotlin.math.min

object SizePlanner {
    internal const val CONTAINER_OVERHEAD_RATIO = 0.03
    const val MIN_VIDEO_BITRATE_BPS = 64_000
    const val MAX_BITRATE_RETRIES = 3
    private const val RETRY_SAFETY_FACTOR = 0.96
    private const val STALLED_DELTA_RATIO = 0.01
    private const val STALLED_STEP_DOWN = 0.88
    private const val MIN_STEP_DOWN = 0.90
    private const val FLOOR_DELTA_RATIO = 0.005

    fun videoBitrate(targetMb: Double, durationMs: Long, audioBitrate: Int = 128_000): Int {
        require(targetMb > 0 && durationMs > 0)
        val totalBits = targetMb * 1024.0 * 1024.0 * 8.0
        val usableBits = totalBits * (1.0 - CONTAINER_OVERHEAD_RATIO)
        val audioBits = audioBitrate.toDouble() * durationMs / 1000.0
        val bitsPerSecond = (usableBits - audioBits).coerceAtLeast(0.0) / (durationMs / 1000.0)
        return floor(bitsPerSecond).coerceIn(0.0, Int.MAX_VALUE.toDouble()).toInt()
    }

    fun adjustedBitrate(current: Int, targetBytes: Long, actualBytes: Long): Int {
        if (current <= 0 || targetBytes <= 0 || actualBytes <= 0) return current.coerceAtLeast(1)
        val scaled = floor(current.toDouble() * targetBytes.toDouble() / actualBytes.toDouble() * 0.98)
        return scaled.coerceIn(1.0, Int.MAX_VALUE.toDouble()).toInt()
    }

    fun estimatedAudioBytes(audioBitrate: Int, durationMs: Long): Long {
        if (audioBitrate <= 0 || durationMs <= 0L) return 0L
        return floor(audioBitrate.toDouble() * (durationMs / 1000.0) / 8.0)
            .coerceAtLeast(0.0)
            .toLong()
    }

    /**
     * Progressive target-size retry bitrate (matching desktop v144): subtracts
     * fixed audio bytes before scaling, applies a 0.96 safety factor, and cuts
     * more aggressively if the previous retry stalled (<1% size reduction).
     * Returns null when already at [minBitrateBps] or when no lower step exists.
     */
    fun nextRetryBitrate(
        currentBitrate: Int,
        targetBytes: Long,
        actualBytes: Long,
        audioBytes: Long = 0L,
        retryAttempt: Int = 1,
        previousBytes: Long? = null,
        minBitrateBps: Int = MIN_VIDEO_BITRATE_BPS,
    ): Int? {
        if (currentBitrate <= minBitrateBps || targetBytes <= 0L || actualBytes <= 0L) return null
        val safeAudio = audioBytes.coerceAtLeast(0L)
        val estVideoBytes = (actualBytes - safeAudio).coerceAtLeast(1L)
        val targetVideoBytes = (targetBytes - safeAudio).coerceAtLeast(1L)
        val videoRatio = targetVideoBytes.toDouble() / estVideoBytes.toDouble()
        var adjusted = floor(currentBitrate.toDouble() * videoRatio * RETRY_SAFETY_FACTOR)
            .coerceIn(minBitrateBps.toDouble(), Int.MAX_VALUE.toDouble())
            .toInt()
        val stalled = previousBytes != null &&
            previousBytes > 0L &&
            (previousBytes - actualBytes).toDouble() / previousBytes.toDouble() < STALLED_DELTA_RATIO
        if (retryAttempt >= 2 && stalled) {
            val stalledCap = floor(currentBitrate.toDouble() * STALLED_STEP_DOWN)
                .toInt()
                .coerceAtLeast(minBitrateBps)
            adjusted = minOf(adjusted, stalledCap)
        }
        if (adjusted >= currentBitrate) {
            adjusted = floor(currentBitrate.toDouble() * MIN_STEP_DOWN)
                .toInt()
                .coerceAtLeast(minBitrateBps)
        }
        return if (adjusted < currentBitrate) adjusted else null
    }

    fun isFloorReached(previousBytes: Long?, actualBytes: Long): Boolean {
        if (previousBytes == null || previousBytes <= 0L || actualBytes <= 0L) return false
        return abs(actualBytes - previousBytes).toDouble() / previousBytes.toDouble() < FLOOR_DELTA_RATIO
    }

    fun exceedsTolerance(actualBytes: Long, targetBytes: Long): Boolean =
        actualBytes > targetBytes

    fun roundDownEven(value: Int): Int = (value and 1.inv()).coerceAtLeast(2)

    /**
     * Returns an even short-side length to pass to
     * `Presentation.createForShortSide(shortSide).copyWithUnsetSideRoundedTo(2)`,
     * or null when no scaling is required and both source dimensions are already even.
     */
    fun evenShortSideForScale(displayWidth: Int, displayHeight: Int, requestedMaxHeight: Int?): Int? {
        val sourceShortSide = if (displayWidth > 0 && displayHeight > 0) {
            min(displayWidth, displayHeight)
        } else {
            0
        }
        val target = requestedMaxHeight?.takeIf {
            it > 0 && (sourceShortSide <= 0 || it < sourceShortSide)
        }
        if (target != null) {
            return roundDownEven(target)
        }
        if (displayWidth > 0 && displayHeight > 0 && (displayWidth % 2 != 0 || displayHeight % 2 != 0)) {
            return roundDownEven(sourceShortSide)
        }
        return null
    }

    fun formatMb(bytes: Long): String =
        String.format(Locale.US, "%.2f", bytes / (1024.0 * 1024.0))

    fun formatTargetMb(targetMb: Double): String =
        if (targetMb % 1.0 == 0.0) targetMb.toInt().toString() else String.format(Locale.US, "%.2f", targetMb).trimEnd('0').trimEnd('.')

    fun formatOverTargetMessage(
        actualBytes: Long,
        targetMb: Double,
        hitBitrateFloor: Boolean,
        encoderLabel: String,
    ): String {
        val actual = formatMb(actualBytes)
        val target = formatTargetMb(targetMb)
        val detail = if (hitBitrateFloor) {
            "$actual MB vs $target MB target; minimum bitrate reached"
        } else {
            "$actual MB vs $target MB target"
        }
        return "Saved over target ($detail) — try lowering resolution or trimming the video • $encoderLabel"
    }
}
