package com.jms1717.eightmblocal.compression

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class SizePlannerTest {
    @Test fun targetBitrateReservesAacAudio() {
        assertEquals(956_926, SizePlanner.videoBitrate(8.0, 60_000))
    }

    @Test fun customAudioBitrateChangesVideoBudget() {
        val muted = SizePlanner.videoBitrate(8.0, 60_000, audioBitrate = 0)
        val highQualityAudio = SizePlanner.videoBitrate(8.0, 60_000, audioBitrate = 192_000)
        assertEquals(192_000, muted - highQualityAudio)
    }

    @Test fun shortClipDoesNotOverflowInt() {
        assertEquals(Int.MAX_VALUE, SizePlanner.videoBitrate(50.0, 100, audioBitrate = 0))
    }

    @Test fun overageCheckIsStrict() {
        assertFalse(SizePlanner.exceedsTolerance(10_000, 10_000))
        assertTrue(SizePlanner.exceedsTolerance(10_001, 10_000))
    }

    @Test fun adjustedBitrateIncludesSafetyMargin() {
        assertEquals(784_000, SizePlanner.adjustedBitrate(1_000_000, 8_000_000, 10_000_000))
    }

    @Test fun nextRetryBitrateSubtractsAudioBudget() {
        val audioBytes = SizePlanner.estimatedAudioBytes(128_000, 60_000)
        assertEquals(960_000L, audioBytes)
        val retry = SizePlanner.nextRetryBitrate(
            currentBitrate = 140_000,
            targetBytes = 2_097_152L,
            actualBytes = 2_300_000L,
            audioBytes = audioBytes,
            retryAttempt = 1,
        )
        assertEquals(114_054, retry)
    }

    @Test fun nextRetryBitrateStepsDownHarderWhenStalled() {
        val retry = SizePlanner.nextRetryBitrate(
            currentBitrate = 1_000_000,
            targetBytes = 10_000_000L,
            actualBytes = 10_150_000L,
            audioBytes = 0L,
            retryAttempt = 2,
            previousBytes = 10_200_000L,
        )
        assertEquals(880_000, retry)
    }

    @Test fun nextRetryBitrateStopsAtMinimumFloor() {
        assertNull(
            SizePlanner.nextRetryBitrate(
                currentBitrate = SizePlanner.MIN_VIDEO_BITRATE_BPS,
                targetBytes = 1_000_000L,
                actualBytes = 1_500_000L,
            ),
        )
    }

    @Test fun floorDetectionMatchesHalfPercentThreshold() {
        assertTrue(SizePlanner.isFloorReached(10_000_000L, 9_960_000L))
        assertFalse(SizePlanner.isFloorReached(10_000_000L, 9_900_000L))
        assertFalse(SizePlanner.isFloorReached(null, 9_900_000L))
    }

    @Test fun evenShortSideAvoidsOddEncoderDimensions() {
        // 16:9 1080p -> 240p and 480p produce even short sides; Presentation.copyWithUnsetSideRoundedTo(2) rounds long side.
        assertEquals(240, SizePlanner.evenShortSideForScale(1920, 1080, 240))
        assertEquals(480, SizePlanner.evenShortSideForScale(1920, 1080, 480))
        // Portrait 1080x1920 -> 480p returns 480 short side.
        assertEquals(480, SizePlanner.evenShortSideForScale(1080, 1920, 480))
        // Odd requested target rounds down to even.
        assertEquals(478, SizePlanner.evenShortSideForScale(1920, 1080, 479))
        // Even source at "Source" (null) needs no scaling.
        assertNull(SizePlanner.evenShortSideForScale(1920, 1080, null))
        // Odd-width source at "Source" still triggers even rounding.
        assertEquals(480, SizePlanner.evenShortSideForScale(853, 480, null))
        assertEquals(240, SizePlanner.evenShortSideForScale(427, 240, null))
    }

    @Test fun overTargetWarningIncludesActualTargetAndActionableAdvice() {
        val standard = SizePlanner.formatOverTargetMessage(
            actualBytes = 8_749_343L,
            targetMb = 8.0,
            hitBitrateFloor = false,
            encoderLabel = "Software: c2.android.avc.encoder",
        )
        assertTrue(standard.contains("Saved over target"))
        assertTrue(standard.contains("8.34 MB"))
        assertTrue(standard.contains("8 MB target"))
        assertTrue(standard.contains("lowering resolution"))
        assertTrue(standard.contains("trimming"))

        val floor = SizePlanner.formatOverTargetMessage(
            actualBytes = 12_111_052L,
            targetMb = 4.0,
            hitBitrateFloor = true,
            encoderLabel = "Software: c2.android.avc.encoder",
        )
        assertTrue(floor.contains("minimum bitrate reached"))
        assertTrue(floor.contains("4 MB target"))
    }
}
