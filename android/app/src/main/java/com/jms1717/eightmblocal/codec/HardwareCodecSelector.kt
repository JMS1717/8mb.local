package com.jms1717.eightmblocal.codec

import android.media.MediaCodec
import android.media.MediaCodecInfo
import android.media.MediaCodecList
import android.media.MediaFormat
import android.os.Build
import android.view.Surface
import androidx.annotation.RequiresApi
import androidx.media3.common.util.UnstableApi
import androidx.media3.transformer.EncoderSelector
import com.google.common.collect.ImmutableList
import java.util.concurrent.ConcurrentHashMap

data class CodecCandidate(
    val info: MediaCodecInfo,
    val mimeType: String,
    val hardware: Boolean,
) {
    val name: String get() = info.name
}

/** Discovers, starts, and prioritizes the device's actual MediaCodec encoders. */
@UnstableApi
object HardwareCodecSelector {
    private val candidateCache = ConcurrentHashMap<String, List<CodecCandidate>>()

    fun candidates(mimeType: String): List<CodecCandidate> =
        candidateCache.getOrPut(mimeType.lowercase()) {
            val seen = mutableSetOf<String>()
            MediaCodecList(MediaCodecList.ALL_CODECS).codecInfos
                .asSequence()
                .filter { info ->
                    info.isEncoder &&
                        (Build.VERSION.SDK_INT < 29 || !isAliasApi29(info)) &&
                        info.supportedTypes.any { type -> type.equals(mimeType, true) }
                }
                .map { CodecCandidate(it, mimeType, isHardware(it)) }
                .filter { seen.add(it.name) }
                .sortedWith(compareByDescending<CodecCandidate> { it.hardware }.thenBy { it.name })
                .filter(::canConfigureAndStart)
                .toList()
        }

    fun encoderSelector(candidate: CodecCandidate): EncoderSelector = EncoderSelector { requested ->
        if (requested.equals(candidate.mimeType, true)) {
            ImmutableList.of(candidate.info)
        } else {
            ImmutableList.of()
        }
    }

    /** Hardware decoder components exposed by the OEM's MediaCodec stack. */
    fun hardwareDecoderNames(mimeType: String): List<String> =
        MediaCodecList(MediaCodecList.ALL_CODECS).codecInfos
            .asSequence()
            .filter { info ->
                !info.isEncoder &&
                    (Build.VERSION.SDK_INT < 29 || !isAliasApi29(info)) &&
                    isHardware(info)
            }
            .filter { it.supportedTypes.any { type -> type.equals(mimeType, true) } }
            .map { it.name }
            .distinct()
            .sorted()
            .toList()

    fun isHardwareName(name: String): Boolean {
        val info = MediaCodecList(MediaCodecList.ALL_CODECS).codecInfos.firstOrNull { it.name == name }
        return info?.let(::isHardware) ?: false
    }

    private fun canConfigureAndStart(candidate: CodecCandidate): Boolean {
        var codec: MediaCodec? = null
        var inputSurface: Surface? = null
        var started = false
        return try {
            val (probeWidth, probeHeight) = probeDimensions(candidate)
            val format = MediaFormat.createVideoFormat(candidate.mimeType, probeWidth, probeHeight).apply {
                setInteger(MediaFormat.KEY_BIT_RATE, 512_000)
                setInteger(MediaFormat.KEY_FRAME_RATE, 24)
                setInteger(MediaFormat.KEY_I_FRAME_INTERVAL, 1)
                setInteger(
                    MediaFormat.KEY_COLOR_FORMAT,
                    MediaCodecInfo.CodecCapabilities.COLOR_FormatSurface,
                )
            }
            codec = MediaCodec.createByCodecName(candidate.name)
            codec.configure(format, null, null, MediaCodec.CONFIGURE_FLAG_ENCODE)
            inputSurface = codec.createInputSurface()
            codec.start()
            started = true
            true
        } catch (_: Exception) {
            false
        } finally {
            if (started) runCatching { codec?.stop() }
            runCatching { codec?.release() }
            runCatching { inputSurface?.release() }
        }
    }

    private fun probeDimensions(candidate: CodecCandidate): Pair<Int, Int> {
        val defaultWidth = 640
        val defaultHeight = 360
        return runCatching {
            val videoCaps = candidate.info.getCapabilitiesForType(candidate.mimeType).videoCapabilities
                ?: return@runCatching defaultWidth to defaultHeight
            var width = videoCaps.supportedWidths.clamp(defaultWidth)
            var height = videoCaps.supportedHeights.clamp(defaultHeight)
            val wAlign = videoCaps.widthAlignment
            val hAlign = videoCaps.heightAlignment
            if (wAlign > 1 && width % wAlign != 0) {
                width = (width - (width % wAlign)).coerceAtLeast(videoCaps.supportedWidths.lower)
            }
            if (hAlign > 1 && height % hAlign != 0) {
                height = (height - (height % hAlign)).coerceAtLeast(videoCaps.supportedHeights.lower)
            }
            width to height
        }.getOrDefault(defaultWidth to defaultHeight)
    }

    private fun isHardware(info: MediaCodecInfo): Boolean {
        if (Build.VERSION.SDK_INT >= 29) return isHardwareApi29(info)
        val name = info.name.lowercase()
        return listOf(
            "omx.google.",
            "c2.android.",
            "c2.google.",
            ".sw.",
            ".software",
            "ffmpeg",
            "libav",
        ).none(name::contains)
    }

    @RequiresApi(29)
    private fun isHardwareApi29(info: MediaCodecInfo): Boolean = info.isHardwareAccelerated

    @RequiresApi(29)
    private fun isAliasApi29(info: MediaCodecInfo): Boolean = info.isAlias
}
