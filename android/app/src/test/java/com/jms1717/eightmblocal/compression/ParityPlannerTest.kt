package com.jms1717.eightmblocal.compression

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class ParityPlannerTest {
    @Test
    fun autoAudioKeepsDesktopDefaultWhenThereIsRoom() {
        assertEquals(128, AutoAudioPlanner.chooseKbps(19.7, 60_000, 128))
    }

    @Test
    fun autoAudioDownshiftsForTinyTargets() {
        assertEquals(32, AutoAudioPlanner.chooseKbps(1.0, 120_000, 128))
    }

    @Test
    fun autoAudioCapsShareAtTwentyFivePercentOfUsableBudget() {
        assertEquals(48, AutoAudioPlanner.chooseKbps(8.0, 300_000, 128))
    }

    @Test
    fun autoResolutionKeepsHighDensitySource() {
        assertEquals(2160, AutoResolutionPlanner.chooseHeight(3840, 2160, 8_000.0, 240))
    }

    @Test
    fun autoResolutionProtectsStarvedVideo() {
        assertEquals(720, AutoResolutionPlanner.chooseHeight(3840, 2160, 500.0, 240))
    }

    @Test
    fun autoResolutionAccountsForAndroidAv1MimeType() {
        val h264Height = AutoResolutionPlanner.chooseHeight(1920, 1080, 700.0, 240, codec = "video/avc")
        val av1Height = AutoResolutionPlanner.chooseHeight(1920, 1080, 700.0, 240, codec = "video/av01")
        assertTrue(av1Height!! >= h264Height!!)
    }
}
