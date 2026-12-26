package com.jms1717.eightmblocal.compression

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import kotlin.math.roundToLong

class FrameRateCapTest {
    private fun simulate(inputFps: Double, capFps: Float, durationSeconds: Int = 5): Int {
        val scheduler = FrameRateCapScheduler(capFps)
        val totalFrames = (inputFps * durationSeconds).toInt()
        var kept = 0
        for (i in 0 until totalFrames) {
            val ptsUs = (i * 1_000_000.0 / inputFps).roundToLong()
            if (scheduler.shouldKeepFrame(ptsUs)) {
                kept += 1
            }
        }
        return kept
    }

    @Test
    fun caps30FpsTo24Fps() {
        val kept = simulate(inputFps = 30.0, capFps = 24f, durationSeconds = 5)
        assertEquals(120, kept)
    }

    @Test
    fun caps60FpsTo24Fps() {
        val kept = simulate(inputFps = 60.0, capFps = 24f, durationSeconds = 5)
        assertEquals(120, kept)
    }

    @Test
    fun caps60FpsTo30Fps() {
        val kept = simulate(inputFps = 60.0, capFps = 30f, durationSeconds = 5)
        assertEquals(150, kept)
    }

    @Test
    fun caps60FpsTo48Fps() {
        val kept = simulate(inputFps = 60.0, capFps = 48f, durationSeconds = 5)
        assertEquals(240, kept)
    }

    @Test
    fun preservesFramesWhenInputEqualsOrIsBelowCap() {
        assertEquals(120, simulate(inputFps = 24.0, capFps = 24f, durationSeconds = 5))
        assertEquals(120, simulate(inputFps = 24.0, capFps = 30f, durationSeconds = 5))
        assertEquals(150, simulate(inputFps = 30.0, capFps = 60f, durationSeconds = 5))
    }

    @Test
    fun handlesTimestampResetAndNonMonotonicInput() {
        val scheduler = FrameRateCapScheduler(24f)
        assertTrue(scheduler.shouldKeepFrame(0L))
        assertTrue(scheduler.shouldKeepFrame(100_000L))
        // Non-monotonic timestamp resets cleanly instead of dropping everything.
        assertTrue(scheduler.shouldKeepFrame(0L))
    }
}
