package com.jms1717.eightmblocal.compression

import android.content.Context
import android.media.MediaMetadataRetriever
import android.net.Uri
import android.os.Handler
import android.os.Looper
import androidx.media3.common.Effect
import androidx.media3.common.MediaItem
import androidx.media3.common.MimeTypes
import androidx.media3.common.util.UnstableApi
import androidx.media3.effect.Presentation
import androidx.media3.transformer.Composition
import androidx.media3.transformer.AudioEncoderSettings
import androidx.media3.transformer.DefaultEncoderFactory
import androidx.media3.transformer.EditedMediaItem
import androidx.media3.transformer.EditedMediaItemSequence
import androidx.media3.transformer.Effects
import androidx.media3.transformer.ExportException
import androidx.media3.transformer.ExportResult
import androidx.media3.transformer.ProgressHolder
import androidx.media3.transformer.Transformer
import androidx.media3.transformer.VideoEncoderSettings
import com.jms1717.eightmblocal.codec.CodecCandidate
import com.jms1717.eightmblocal.codec.HardwareCodecSelector
import org.json.JSONObject
import java.io.File
import java.util.concurrent.Executors
import kotlin.math.max
import kotlin.math.min

data class CompressionRequest(
    val inputUri: Uri,
    val outputUri: Uri,
    val targetMb: Double,
    val videoBitrateOverride: Int?,
    val videoMime: String,
    val maxHeight: Int?,
    val autoResolution: Boolean,
    val minAutoHeight: Int,
    val maxFps: Int?,
    val audioBitrate: Int,
    val autoAudioBitrate: Boolean,
    val audioMime: String,
    val keepAudio: Boolean,
    val audioOnly: Boolean,
    val allowSoftwareFallback: Boolean,
    val trimStartMs: Long,
    val trimEndMs: Long?,
)

data class CompressionResult(
    val outputUri: Uri,
    val actualBytes: Long,
    val requestedMime: String,
    val actualEncoder: String,
    val hardwareUsed: Boolean,
    val fallbackOccurred: Boolean,
    val bitrateRetried: Boolean,
    val targetBytes: Long? = null,
    val targetMissed: Boolean = false,
    val hitBitrateFloor: Boolean = false,
)

interface CompressionListener {
    fun onProgress(percent: Int, encoder: String, hardware: Boolean)
    fun onComplete(result: CompressionResult)
    fun onError(message: String)
    fun onCancelled()
}

/** One-job Media3 exporter with hardware-first codec and size fallback logic. */
@UnstableApi
class CompressionEngine(
    private val context: Context,
    private val listener: CompressionListener,
) {
    private val handler = Handler(Looper.getMainLooper())
    private val ioExecutor = Executors.newSingleThreadExecutor()
    private var transformer: Transformer? = null
    @Volatile
    private var cancelled = false
    private var activeTemp: File? = null

    fun start(request: CompressionRequest) {
        check(Looper.myLooper() == Looper.getMainLooper())
        cancelled = false
        val media = try {
            mediaProperties(request.inputUri)
        } catch (error: Exception) {
            listener.onError("Could not read input video metadata: ${error.message ?: "unknown error"}")
            return
        }
        val durationMs = media.durationMs
        if (durationMs <= 0L) {
            listener.onError("The selected video has no readable duration")
            return
        }
        val trimStart = request.trimStartMs
        val trimEnd = request.trimEndMs ?: durationMs
        if (trimStart < 0L || trimStart >= trimEnd || trimEnd > durationMs) {
            listener.onError(
                "Invalid trim range: start (${trimStart} ms) and end (${trimEnd} ms) must be within 0..${durationMs} ms",
            )
            return
        }
        if (request.audioOnly) {
            attemptAudio(request, durationMs)
            return
        }
        val candidates = try {
            HardwareCodecSelector.candidates(request.videoMime).filter {
                request.allowSoftwareFallback || it.hardware
            }
        } catch (error: Exception) {
            listener.onError("Could not probe device encoders: ${error.message ?: "unknown error"}")
            return
        }
        if (candidates.isEmpty()) {
            listener.onError(
                if (request.allowSoftwareFallback) {
                    "No working encoder can configure and start for ${request.videoMime}"
                } else {
                    "No working hardware encoder is available for ${request.videoMime}"
                },
            )
            return
        }
        val effectiveDurationMs = (trimEnd - trimStart).coerceAtLeast(1)
        val effectiveAudioBitrate = if (
            request.keepAudio && request.autoAudioBitrate && request.videoBitrateOverride == null
        ) {
            AutoAudioPlanner.chooseKbps(request.targetMb, effectiveDurationMs, request.audioBitrate / 1000) * 1000
        } else request.audioBitrate
        val bitrate = request.videoBitrateOverride ?: SizePlanner.videoBitrate(
            request.targetMb,
            effectiveDurationMs,
            if (request.keepAudio) effectiveAudioBitrate else 0,
        )
        val effectiveHeight = if (request.autoResolution) {
            AutoResolutionPlanner.chooseHeight(
                media.displayWidth,
                media.displayHeight,
                bitrate / 1000.0,
                request.minAutoHeight,
                fps = request.maxFps?.toDouble(),
                codec = request.videoMime,
            )
        } else request.maxHeight
        attempt(
            request.copy(audioBitrate = effectiveAudioBitrate, maxHeight = effectiveHeight),
            media,
            candidates,
            candidateIndex = 0,
            bitrate = bitrate,
            retryCount = 0,
            previousBytes = null,
        )
    }

    fun cancel() {
        release(notifyCancelled = true)
    }

    fun release(notifyCancelled: Boolean = false) {
        val wasCancelled = cancelled
        cancelled = true
        transformer?.cancel()
        transformer = null
        handler.removeCallbacksAndMessages(null)
        activeTemp?.delete()
        activeTemp = null
        if (notifyCancelled && !wasCancelled) {
            listener.onCancelled()
        }
        if (!notifyCancelled) {
            ioExecutor.shutdownNow()
        }
    }

    private fun copyTempToOutputAsync(
        temp: File,
        outputUri: Uri,
        onSuccess: (Long) -> Unit,
        onFailure: (Exception) -> Unit,
    ) {
        val bytes = temp.length()
        ioExecutor.execute {
            try {
                if (cancelled) {
                    temp.delete()
                    return@execute
                }
                context.contentResolver.openOutputStream(outputUri, "w")?.use { output ->
                    temp.inputStream().buffered(COPY_BUFFER_BYTES).use { input ->
                        val buffer = ByteArray(COPY_BUFFER_BYTES)
                        while (true) {
                            if (cancelled) {
                                error("Export cancelled")
                            }
                            val read = input.read(buffer)
                            if (read <= 0) break
                            output.write(buffer, 0, read)
                        }
                        output.flush()
                    }
                } ?: error("Could not open the selected output document")
                handler.post {
                    if (cancelled) return@post
                    onSuccess(bytes)
                }
            } catch (error: Exception) {
                handler.post {
                    if (cancelled) return@post
                    onFailure(error)
                }
            } finally {
                temp.delete()
                handler.post {
                    if (activeTemp == temp) activeTemp = null
                }
            }
        }
    }

    private fun attemptAudio(request: CompressionRequest, durationMs: Long) {
        if (cancelled) return
        val effectiveDurationMs = (
            (request.trimEndMs ?: durationMs).coerceAtMost(durationMs) - request.trimStartMs
        ).coerceAtLeast(1)
        val effectiveAudioBitrate = if (request.autoAudioBitrate) {
            AutoAudioPlanner.chooseKbps(request.targetMb, effectiveDurationMs, request.audioBitrate / 1000) * 1000
        } else request.audioBitrate
        val resolvedRequest = request.copy(audioBitrate = effectiveAudioBitrate)
        val temp = File.createTempFile("8mblocal-audio-", ".m4a", context.cacheDir).also {
            it.delete()
            activeTemp = it
        }
        val encoderFactory = DefaultEncoderFactory.Builder(context)
            .setRequestedAudioEncoderSettings(
                AudioEncoderSettings.Builder().setBitrate(effectiveAudioBitrate).build(),
            )
            .setEnableFallback(true)
            .build()
        val exportListener = object : Transformer.Listener {
            override fun onCompleted(composition: Composition, exportResult: ExportResult) {
                if (cancelled) {
                    temp.delete()
                    return
                }
                handler.removeCallbacksAndMessages(null)
                transformer = null
                val actualName = exportResult.audioEncoderName ?: "Android audio encoder"
                copyTempToOutputAsync(
                    temp = temp,
                    outputUri = request.outputUri,
                    onSuccess = { bytes ->
                        val result = CompressionResult(
                            request.outputUri,
                            bytes,
                            request.audioMime,
                            actualName,
                            HardwareCodecSelector.isHardwareName(actualName),
                            fallbackOccurred = false,
                            bitrateRetried = false,
                        )
                        writeDiagnostic(resolvedRequest, result, listOf(actualName))
                        listener.onComplete(result)
                    },
                    onFailure = { error ->
                        listener.onError("Could not save output: ${error.message}")
                    },
                )
            }

            override fun onError(
                composition: Composition,
                exportResult: ExportResult,
                exportException: ExportException,
            ) {
                if (cancelled) {
                    temp.delete()
                    return
                }
                handler.removeCallbacksAndMessages(null)
                temp.delete()
                activeTemp = null
                transformer = null
                listener.onError(
                    "Audio export failed (${exportException.errorCodeName}): ${exportException.message}" +
                        friendlyErrorHint(exportException.message),
                )
            }
        }
        transformer = Transformer.Builder(context)
            .setAudioMimeType(request.audioMime)
            .setEncoderFactory(encoderFactory)
            .addListener(exportListener)
            .build()
        val clip = MediaItem.ClippingConfiguration.Builder()
            .setStartPositionMs(request.trimStartMs)
            .apply { request.trimEndMs?.let(::setEndPositionMs) }
            .build()
        val edited = EditedMediaItem.Builder(
            MediaItem.Builder().setUri(request.inputUri).setClippingConfiguration(clip).build(),
        ).setRemoveVideo(true).build()
        listener.onProgress(0, "Android audio encoder", false)
        transformer?.start(edited, temp.absolutePath)
        pollProgress("Android audio encoder", false)
    }

    private fun attempt(
        request: CompressionRequest,
        media: MediaProperties,
        candidates: List<CodecCandidate>,
        candidateIndex: Int,
        bitrate: Int,
        retryCount: Int,
        previousBytes: Long?,
    ) {
        if (cancelled) return
        if (candidateIndex >= candidates.size) {
            listener.onError("Every hardware and software encoder failed to start the export")
            return
        }
        val candidate = candidates[candidateIndex]
        val temp = File.createTempFile("8mblocal-", ".mp4", context.cacheDir).also {
            it.delete()
            activeTemp = it
        }
        val effectiveBitrate = max(SizePlanner.MIN_VIDEO_BITRATE_BPS, bitrate)
        val encoderFactoryBuilder = DefaultEncoderFactory.Builder(context)
            .setVideoEncoderSelector(HardwareCodecSelector.encoderSelector(candidate))
            .setRequestedVideoEncoderSettings(
                VideoEncoderSettings.Builder().setBitrate(effectiveBitrate).build(),
            )
            .setEnableFallback(false)
        if (request.keepAudio) {
            encoderFactoryBuilder.setRequestedAudioEncoderSettings(
                AudioEncoderSettings.Builder().setBitrate(request.audioBitrate).build(),
            )
        }
        val encoderFactory = encoderFactoryBuilder.build()

        val exportListener = object : Transformer.Listener {
            override fun onCompleted(composition: Composition, exportResult: ExportResult) {
                if (cancelled) {
                    temp.delete()
                    return
                }
                handler.removeCallbacksAndMessages(null)
                transformer = null
                val actualName = exportResult.videoEncoderName ?: candidate.name
                val bytes = temp.length()
                val targetBytes = (request.targetMb * 1024.0 * 1024.0).toLong()
                val effectiveDurationMs = (
                    (request.trimEndMs ?: media.durationMs).coerceAtMost(media.durationMs) - request.trimStartMs
                ).coerceAtLeast(1L)
                val audioBytes = if (request.keepAudio) {
                    SizePlanner.estimatedAudioBytes(request.audioBitrate, effectiveDurationMs)
                } else {
                    0L
                }
                if (request.videoBitrateOverride == null &&
                    retryCount < SizePlanner.MAX_BITRATE_RETRIES &&
                    SizePlanner.exceedsTolerance(bytes, targetBytes)
                ) {
                    val adjusted = SizePlanner.nextRetryBitrate(
                        currentBitrate = effectiveBitrate,
                        targetBytes = targetBytes,
                        actualBytes = bytes,
                        audioBytes = audioBytes,
                        retryAttempt = retryCount + 1,
                        previousBytes = previousBytes,
                    )
                    if (adjusted != null) {
                        temp.delete()
                        activeTemp = null
                        attempt(
                            request,
                            media,
                            candidates,
                            candidateIndex,
                            adjusted,
                            retryCount = retryCount + 1,
                            previousBytes = bytes,
                        )
                        return
                    }
                }
                copyTempToOutputAsync(
                    temp = temp,
                    outputUri = request.outputUri,
                    onSuccess = { savedBytes ->
                        val hardware = HardwareCodecSelector.isHardwareName(actualName)
                        val fallback = candidateIndex > 0 || !hardware
                        val enforcedTargetBytes = if (request.videoBitrateOverride == null) targetBytes else null
                        val targetMissed = enforcedTargetBytes != null &&
                            SizePlanner.exceedsTolerance(savedBytes, enforcedTargetBytes)
                        val hitBitrateFloor = targetMissed && (
                            effectiveBitrate <= SizePlanner.MIN_VIDEO_BITRATE_BPS ||
                                SizePlanner.isFloorReached(previousBytes, savedBytes)
                            )
                        val result = CompressionResult(
                            outputUri = request.outputUri,
                            actualBytes = savedBytes,
                            requestedMime = request.videoMime,
                            actualEncoder = actualName,
                            hardwareUsed = hardware,
                            fallbackOccurred = fallback,
                            bitrateRetried = retryCount > 0,
                            targetBytes = enforcedTargetBytes,
                            targetMissed = targetMissed,
                            hitBitrateFloor = hitBitrateFloor,
                        )
                        writeDiagnostic(request, result, candidates.map { it.name })
                        listener.onComplete(result)
                    },
                    onFailure = { error ->
                        listener.onError("Could not save output: ${error.message}")
                    },
                )
            }

            override fun onError(
                composition: Composition,
                exportResult: ExportResult,
                exportException: ExportException,
            ) {
                if (cancelled) {
                    temp.delete()
                    return
                }
                handler.removeCallbacksAndMessages(null)
                temp.delete()
                activeTemp = null
                transformer = null
                val isVideoEncoderError =
                    exportException.errorCode == ExportException.ERROR_CODE_ENCODER_INIT_FAILED ||
                        exportException.errorCode == ExportException.ERROR_CODE_ENCODING_FAILED ||
                        exportException.errorCode == ExportException.ERROR_CODE_ENCODING_FORMAT_UNSUPPORTED
                if (isVideoEncoderError && candidateIndex + 1 < candidates.size) {
                    attempt(
                        request,
                        media,
                        candidates,
                        candidateIndex + 1,
                        bitrate,
                        retryCount,
                        previousBytes,
                    )
                } else {
                    val category = when (exportException.errorCode) {
                        ExportException.ERROR_CODE_ENCODER_INIT_FAILED,
                        ExportException.ERROR_CODE_ENCODING_FAILED,
                        ExportException.ERROR_CODE_ENCODING_FORMAT_UNSUPPORTED,
                        -> "Video encoder failed"
                        ExportException.ERROR_CODE_MUXING_FAILED -> "Container muxing failed"
                        ExportException.ERROR_CODE_IO_FILE_NOT_FOUND -> "Input file could not be read"
                        else -> "Export failed"
                    }
                    listener.onError(
                        "$category (${exportException.errorCodeName}): ${exportException.message}" +
                            friendlyErrorHint(exportException.message),
                    )
                }
            }
        }

        transformer = Transformer.Builder(context)
            .setVideoMimeType(request.videoMime)
            .setAudioMimeType(request.audioMime)
            .setEncoderFactory(encoderFactory)
            .addListener(exportListener)
            .build()

        val clip = MediaItem.ClippingConfiguration.Builder()
            .setStartPositionMs(request.trimStartMs)
            .apply { request.trimEndMs?.let(::setEndPositionMs) }
            .build()
        val mediaItem = MediaItem.Builder()
            .setUri(request.inputUri)
            .setClippingConfiguration(clip)
            .build()
        val videoEffects = mutableListOf<Effect>()
        val evenTargetShortSide = SizePlanner.evenShortSideForScale(
            media.displayWidth,
            media.displayHeight,
            request.maxHeight,
        )
        evenTargetShortSide?.let {
            videoEffects += Presentation.createForShortSide(it).copyWithUnsetSideRoundedTo(2)
        }
        request.maxFps?.takeIf { it > 0 }?.let { capFps ->
            videoEffects += FrameRateCapEffect(capFps.toFloat())
        }
        val edited = EditedMediaItem.Builder(mediaItem)
            .setRemoveAudio(!request.keepAudio)
            .setEffects(Effects(emptyList(), videoEffects))
            .build()
        val sequence = EditedMediaItemSequence.Builder(listOf(edited)).build()
        val compositionBuilder = Composition.Builder(sequence)
        if (request.videoMime.equals(MimeTypes.VIDEO_H264, ignoreCase = true)) {
            compositionBuilder.setHdrMode(Composition.HDR_MODE_TONE_MAP_HDR_TO_SDR_USING_OPEN_GL)
        }
        val composition = compositionBuilder.build()

        listener.onProgress(0, candidate.name, candidate.hardware)
        transformer?.start(composition, temp.absolutePath)
        pollProgress(candidate.name, candidate.hardware)
    }

    private fun pollProgress(encoder: String, hardware: Boolean) {
        if (cancelled) return
        val progress = ProgressHolder()
        val current = transformer ?: return
        if (current.getProgress(progress) == Transformer.PROGRESS_STATE_AVAILABLE) {
            listener.onProgress(progress.progress, encoder, hardware)
        }
        if (!cancelled) {
            handler.postDelayed({ pollProgress(encoder, hardware) }, 500)
        }
    }

    private data class MediaProperties(
        val durationMs: Long,
        val width: Int,
        val height: Int,
        val rotationDegrees: Int,
    ) {
        val displayWidth: Int
            get() = if (rotationDegrees % 180 != 0) height else width
        val displayHeight: Int
            get() = if (rotationDegrees % 180 != 0) width else height
        val shortSide: Int
            get() = min(displayWidth, displayHeight)
    }

    private fun mediaProperties(uri: Uri): MediaProperties {
        val retriever = MediaMetadataRetriever()
        return try {
            retriever.setDataSource(context, uri)
            MediaProperties(
                durationMs = retriever.extractMetadata(MediaMetadataRetriever.METADATA_KEY_DURATION)?.toLongOrNull()
                    ?: error("The selected video has no readable duration"),
                width = retriever.extractMetadata(MediaMetadataRetriever.METADATA_KEY_VIDEO_WIDTH)?.toIntOrNull() ?: 0,
                height = retriever.extractMetadata(MediaMetadataRetriever.METADATA_KEY_VIDEO_HEIGHT)?.toIntOrNull() ?: 0,
                rotationDegrees = retriever.extractMetadata(MediaMetadataRetriever.METADATA_KEY_VIDEO_ROTATION)?.toIntOrNull() ?: 0,
            )
        } finally {
            retriever.release()
        }
    }

    private fun writeDiagnostic(
        request: CompressionRequest,
        result: CompressionResult,
        attempted: List<String>,
    ) {
        val json = JSONObject()
            .put("version", "144.0.3")
            .put("requested_mime", request.videoMime)
            .put("actual_encoder", result.actualEncoder)
            .put("hardware_used", result.hardwareUsed)
            .put("fallback_occurred", result.fallbackOccurred)
            .put("bitrate_retry", result.bitrateRetried)
            .put("actual_bytes", result.actualBytes)
            .put("target_mb", request.targetMb)
            .put("target_missed", result.targetMissed)
            .put("hit_bitrate_floor", result.hitBitrateFloor)
            .put("target_mode", if (request.videoBitrateOverride == null) "size" else "bitrate")
            .put("target_video_kbps", request.videoBitrateOverride?.div(1000) ?: 0)
            .put("max_height", request.maxHeight ?: 0)
            .put("auto_resolution", request.autoResolution)
            .put("min_auto_height", request.minAutoHeight)
            .put("max_fps", request.maxFps ?: 0)
            .put("audio_kbps", if (request.keepAudio) request.audioBitrate / 1000 else 0)
            .put("auto_audio_bitrate", request.autoAudioBitrate)
            .put("audio_mime", if (request.keepAudio) request.audioMime else "none")
            .put("audio_only", request.audioOnly)
            .put("software_fallback_allowed", request.allowSoftwareFallback)
            .put("attempted_encoders", attempted)
        File(context.filesDir, "last-codec-report.json").writeText(json.toString(2))
    }

    private fun friendlyErrorHint(message: String?): String {
        val lower = message.orEmpty().lowercase()
        return when {
            "no space left" in lower || "enospc" in lower ->
                " — Storage is full; free space on the device and retry."
            "permission" in lower || "eacces" in lower ->
                " — Permission denied; re-select the video or pick another save folder."
            "no such file" in lower || "enoent" in lower ->
                " — File is missing or was removed before export finished."
            "invalid data" in lower || "malformed" in lower ->
                " — Input file appears corrupt or contains an unreadable stream."
            "unsupported" in lower ->
                " — Try switching codec to H.264 or lowering resolution."
            else -> ""
        }
    }

    companion object {
        private const val COPY_BUFFER_BYTES = 256 * 1024
    }
}
