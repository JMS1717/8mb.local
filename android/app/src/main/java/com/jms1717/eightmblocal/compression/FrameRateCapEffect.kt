package com.jms1717.eightmblocal.compression

import android.content.Context
import androidx.media3.common.GlObjectsProvider
import androidx.media3.common.GlTextureInfo
import androidx.media3.common.VideoFrameProcessingException
import androidx.media3.common.util.UnstableApi
import androidx.media3.effect.GlEffect
import androidx.media3.effect.GlShaderProgram
import androidx.media3.effect.PassthroughShaderProgram

/**
 * Pure frame-selection scheduler that enforces an average maximum frame rate for
 * arbitrary fractional ratios (such as 30 -> 24 fps or 60 -> 24 fps) without
 * dropping frames when the source is already at or below [targetFps].
 */
internal class FrameRateCapScheduler(targetFps: Float) {
    private val targetIntervalUs: Double
    private var nextAllowedTimestampUs: Double? = null
    private var lastEmittedTimestampUs: Long = Long.MIN_VALUE

    init {
        require(targetFps > 0f && targetFps.isFinite()) { "targetFps must be finite and positive: $targetFps" }
        targetIntervalUs = 1_000_000.0 / targetFps.toDouble()
    }

    fun shouldKeepFrame(presentationTimeUs: Long): Boolean {
        val nextAllowed = nextAllowedTimestampUs
        if (nextAllowed == null || presentationTimeUs < lastEmittedTimestampUs) {
            lastEmittedTimestampUs = presentationTimeUs
            nextAllowedTimestampUs = presentationTimeUs.toDouble() + targetIntervalUs
            return true
        }
        val pts = presentationTimeUs.toDouble()
        if (pts + TIMESTAMP_TOLERANCE_US < nextAllowed) {
            return false
        }
        lastEmittedTimestampUs = presentationTimeUs
        // Advance cleanly by the target interval, resyncing only after a gap larger than
        // one target frame period so slower sources never accumulate negative debt.
        nextAllowedTimestampUs = if (pts >= nextAllowed + targetIntervalUs) {
            pts + targetIntervalUs
        } else {
            nextAllowed + targetIntervalUs
        }
        return true
    }

    fun reset() {
        nextAllowedTimestampUs = null
        lastEmittedTimestampUs = Long.MIN_VALUE
    }

    companion object {
        // 1 ms tolerance avoids dropping frames due to integer microsecond rounding on exact-rate streams.
        private const val TIMESTAMP_TOLERANCE_US = 1_000.0
    }
}

/**
 * Media3 [GlEffect] that caps frame rate using [FrameRateCapScheduler] so non-integer
 * ratios like 30 fps -> 24 fps and 60 fps -> 24 fps work accurately.
 */
@UnstableApi
class FrameRateCapEffect(private val targetFps: Float) : GlEffect {
    init {
        require(targetFps > 0f && targetFps.isFinite()) { "targetFps must be finite and positive: $targetFps" }
    }

    override fun toGlShaderProgram(context: Context, useHdr: Boolean): GlShaderProgram =
        FrameRateCapShaderProgram(targetFps)

    private class FrameRateCapShaderProgram(targetFps: Float) : PassthroughShaderProgram() {
        private val scheduler = FrameRateCapScheduler(targetFps)

        override fun queueInputFrame(
            glObjectsProvider: GlObjectsProvider,
            inputTexture: GlTextureInfo,
            presentationTimeUs: Long,
        ) {
            if (scheduler.shouldKeepFrame(presentationTimeUs)) {
                super.queueInputFrame(glObjectsProvider, inputTexture, presentationTimeUs)
            } else {
                getInputListener().onInputFrameProcessed(inputTexture)
                getInputListener().onReadyToAcceptInputFrame()
            }
        }

        override fun signalEndOfCurrentInputStream() {
            super.signalEndOfCurrentInputStream()
            scheduler.reset()
        }

        override fun flush() {
            super.flush()
            scheduler.reset()
        }

        @Throws(VideoFrameProcessingException::class)
        override fun release() {
            super.release()
            scheduler.reset()
        }
    }
}
